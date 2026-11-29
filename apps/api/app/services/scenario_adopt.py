"""Adopt an equal existing instrument without changing its family, run or sessions."""
from copy import deepcopy
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from app.db.router import get_session_for_current_tenant
from app.db.session import SessionLocal
from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel, ScenarioRegistrationModel, ScenarioCopyModel
from app.models.organizations import OrganizationModel, TenantConfigModel
from app.repositories.family_content import load_family_content
from app.repositories.store import store
from app.schemas.scenarios import ScenarioAdoptResponse
from app.db.platform_operator_audit import append_operator_audit_in_session
from app.services.instrument_snapshot import build_instrument_snapshot
from app.services.org_portal import operator_target
from app.services.platform_operator_tenants import is_local_dedicated_tenant
from app.services.scenario_copies import record_copy, _require_publication
from app.services.assessment_launch_insert import require_launchable_family
from app.services.scenario_locks import lock_library_family
from app.services.scenario_bundle_rules import canonical_bytes
from app.services.scenarios import assigned_dto, library_organization, _scenario


# These exact paths describe authoring history, not assessment content.
AUTHORING_HISTORY_PATHS = (
    ('case', 'blueprint_validation', 'validated_at'), ('case', 'created_at'), ('case', 'updated_at'),
    ('pack', 'approved_at'), ('pack', 'created_at'), ('pack', 'updated_at'),
)


def _normalized(snapshot, identities):
    value = deepcopy(snapshot)
    for path in AUTHORING_HISTORY_PATHS:
        parent = value
        for key in path[:-1]:
            parent = parent[key]
        parent.pop(path[-1], None)
    for key in ('generation_diagnostics', 'generation_mode'):
        value.pop(key, None)
    for key in ('version', 'family_version', 'activated_at', 'family_activated_at'):
        value['task_family'].pop(key, None)
    # build_simulation_spec repeats task_family.version at this identity path.
    value['simulation_spec'].pop('version', None)

    context_paths = {('case', 'context_pack_id'), ('pack', 'permissions', 'context_pack_id')}

    def remove_ids(item, path=()):
        if isinstance(item, dict):
            return {key: remove_ids(child, (*path, key)) for key, child in item.items()
                    if key not in ('tenant_id', 'owner_tenant_id')}
        if isinstance(item, list):
            return [remove_ids(child, (*path, index)) for index, child in enumerate(item)]
        if isinstance(item, str) and item in identities:
            return None if path in context_paths else identities[item]
        return item

    value = remove_ids(value)
    # Simulation source references embed row identities; assessment text is never rewritten.
    for material in value['simulation_spec'].get('materials', []):
        if isinstance(material.get('source_ref'), str):
            for identity in sorted(identities, key=len, reverse=True):
                material['source_ref'] = material['source_ref'].replace(identity, identities[identity])
    return value


def _snapshots(content, tenant_id):
    family = content.family
    identities = {str(family.id): '<family>', str(content.case.id): '<case>'}
    # build_simulation_spec derives this row identity directly from the family ID.
    identities[f'simulation:{family.id}'] = '<simulation>'
    packs = list(dict.fromkeys([content.case.source_pack_id, *(a.source_pack_id for a in family.flow_config.attempts)]))
    groups = {
        'pack': packs,
        'rubric': [family.rubric_id, *(a.rubric_id for a in family.flow_config.attempts)],
        'variant': [variant.id for variant in family.variants],
        'context_pack': [*(content.packs[key].permissions.get('context_pack_id') for key in packs if key in content.packs),
                         content.case.context_pack_id],
    }
    # Reference order defines roles; UUID sorting and component-dictionary order differ between copies.
    for role, values in groups.items():
        for index, identity in enumerate(dict.fromkeys(value for value in values if value is not None)):
            identities[str(identity)] = f'<{role}:{index}>'
    return {attempt.key: _normalized(build_instrument_snapshot(family, tenant_id=tenant_id,
        attempt_key=attempt.key, content=content), identities) for attempt in family.flow_config.attempts}


def _different_paths(left, right, path=''):
    if type(left) is not type(right):
        return [path]
    if isinstance(left, dict):
        result = []
        for key in sorted(left.keys() | right.keys()):
            at = path + '/' + key.replace('~', '~0').replace('/', '~1')
            result.extend([at] if key not in left or key not in right else _different_paths(left[key], right[key], at))
        return result
    if isinstance(left, list):
        if len(left) != len(right):
            return [path]
        return [at for index, (a, b) in enumerate(zip(left, right))
                for at in _different_paths(a, b, path + '/' + str(index))]
    return [] if canonical_bytes(left) == canonical_bytes(right) else [path]


def adopt_scenario(operator, tenant_id, scenario_id, payload):
    with SessionLocal() as db:
        library_id = library_organization(db).id
    with operator_target(operator, library_id), get_session_for_current_tenant() as db:
        db.connection(execution_options={'isolation_level': 'REPEATABLE READ'})
        source = load_family_content(store, db, scenario_id, tenant_id=library_id)
    with operator_target(operator, tenant_id), SessionLocal.begin() as db:
        org = db.scalar(select(OrganizationModel).where(OrganizationModel.id == tenant_id).with_for_update(read=payload.dry_run))
        config = db.scalar(select(TenantConfigModel).where(TenantConfigModel.tenant_id == tenant_id).with_for_update(read=True))
        if config is None:
            raise HTTPException(503, 'Organization configuration is unavailable')
        if config.isolation_tier != 'shared' and not (config.isolation_tier == 'dedicated'
                and is_local_dedicated_tenant(org.id, org.slug)):
            raise HTTPException(409, {'error_code': 'isolated_tenant_unsupported', 'detail': 'This organization cannot adopt scenarios.'})
        registration = db.scalar(select(ScenarioRegistrationModel).where(ScenarioRegistrationModel.id == str(scenario_id)).with_for_update(read=payload.dry_run))
        if org.is_scenario_library or registration is None or (registration.availability == 'restricted' and registration.organization_id != tenant_id):
            raise HTTPException(409, {'error_code': 'scenario_unavailable', 'detail': 'Scenario is unavailable to this organization.'})
        locked = lock_library_family(db, library_id, tenant_id, scenario_id, read=payload.dry_run)
        if source is None or locked is None:
            raise HTTPException(404, 'Scenario not found')
        if locked.status != 'published':
            raise HTTPException(409, {'error_code': 'scenario_draft', 'detail': 'Publish the scenario before assigning it.'})
        if locked.template_lifecycle_status == 'archived':
            raise HTTPException(409, {'error_code': 'scenario_retired', 'detail': 'Scenario is retired.'})
        if locked.version != source.family.version:
            raise HTTPException(409, {'error_code': 'scenario_changed', 'detail': 'Scenario changed during adoption; retry.'})
        local = load_family_content(store, db, payload.task_family_id, tenant_id=tenant_id, for_update=not payload.dry_run)
        run = db.scalar(select(AssessmentRunModel).where(AssessmentRunModel.organization_id == tenant_id,
            AssessmentRunModel.id == str(payload.run_id)).with_for_update(read=payload.dry_run))
        if local is None or run is None:
            raise HTTPException(404, 'Family or run not found')
        if run.task_family_id != str(payload.task_family_id):
            raise HTTPException(422, 'Run must use the specified family')
        for content in (source, local):
            require_launchable_family(content.family)
            _require_publication(content)
        previous = db.get(ScenarioCopyModel, (tenant_id, str(payload.task_family_id)))
        if previous is not None:
            original = db.get(ScenarioAssignmentModel, previous.assignment_id)
            if (original.scenario_id, previous.source_version, previous.family_version) != (
                    str(scenario_id), source.family.version, local.family.version):
                raise HTTPException(409, {'error_code': 'scenario_copy_already_recorded',
                    'detail': 'This family already has different library provenance; use a new family.'})
        if db.scalar(select(ScenarioAssignmentModel.id).where(ScenarioAssignmentModel.tenant_id == tenant_id,
                ScenarioAssignmentModel.scenario_id == str(scenario_id), ScenarioAssignmentModel.removed_at.is_(None))):
            raise HTTPException(409, {'error_code': 'scenario_already_assigned', 'detail': 'Scenario is already assigned.'})
        differences = _different_paths(_snapshots(source, library_id), _snapshots(local, tenant_id))
        result = ScenarioAdoptResponse(scenario_id=str(scenario_id), task_family_id=str(payload.task_family_id),
            run_id=run.id, dry_run=payload.dry_run, differing_paths=differences)
        if payload.dry_run:
            return result
        if differences:
            raise HTTPException(409, {'error_code': 'adopt_content_mismatch', 'differing_paths': differences,
                                      'detail': 'Existing family content differs from the library revision.'})
        description = _scenario(source, registration)
        assignment = ScenarioAssignmentModel(id=str(uuid4()), tenant_id=tenant_id, scenario_id=str(scenario_id),
            scenario_slug=registration.slug, scenario_name=description.name, source_version=source.family.version,
            mode='pinned', task_family_id=str(local.family.id), run_id=run.id, task_count=description.task_count,
            total_minutes=description.total_minutes, assigned_by=operator.subject, idempotency_key='adopt:' + str(uuid4()))
        db.add(assignment)
        db.flush()
        record_copy(db, assignment, family_version=local.family.version)
        append_operator_audit_in_session(db, actor_subject=operator.subject, action='scenario_adopt', outcome='success',
                                         target_tenant_id=tenant_id)
        result.assignment = assigned_dto(db, assignment)
        return result
