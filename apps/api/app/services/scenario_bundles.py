"""Import, push, revert, export and list library scenario bundles; each write is one transaction."""
import json
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import and_, delete, or_, select
from sqlalchemy.exc import IntegrityError

from app.core.security import UserContext
from app.db.platform_operator_audit import append_operator_audit_in_session, append_platform_operator_audit
from app.db.router import get_session_for_current_tenant
from app.db.session import SessionLocal
from app.models.assessments import ScenarioRegistrationModel, ScenarioRevisionModel
from app.models.memory import MemoryChunkModel, MemoryEntryModel
from app.models.organizations import OrganizationModel
from app.repositories.family_content import load_family_content
from app.repositories.store import store
from app.schemas.audit import AuditLog
from app.schemas.contracts import TaskQualitySignal
from app.schemas.intake import BusinessContextPack
from app.schemas.task_families import task_family_row
from app.schemas.scenario_bundles import (ScenarioBundle, ScenarioBundleChange, ScenarioBundleExport,
    ScenarioBundleImportRequest, ScenarioBundleImportResponse, ScenarioBundlePushResponse, ScenarioRevisionListResponse,
    ScenarioRevisionRead)
from app.services.family_content_checks import open_runs_blocking
from app.services.memory import MemoryProjectionService
from app.services.org_portal import operator_target, registered_organization, shared_portal_session
from app.services.scenario_bundle_builder import BuiltScenario, build_scenario_content
from app.services.scenario_bundle_rules import bundle_diff, bundle_error, canonical_bytes, digest
from app.services.scenarios import library_organization
from app.services.scenario_follow_latest import sync_follow_latest
from app.services.scoring_unit_checks import ScoringUnitError, check_version_label_unused


def _check_unit_label(db, tenant_id: str, built: BuiltScenario) -> None:
    """Refuse a unit whose version label the library already stores with other unit bytes."""
    if built.family.scoring_unit is None:
        return
    try:
        check_version_label_unused(db, tenant_id, built.family.scoring_unit)
    except ScoringUnitError as exc:
        raise bundle_error('scoring_version_label_reused', str(exc)) from None


class _SessionRows(MutableMapping):
    """Lets memory projection write inside the caller's transaction; projection only reads and writes by key."""

    def __init__(self, db, rows):
        self._db, self._rows = db, rows

    def __getitem__(self, key):
        row = self._rows.get_in_session(self._db, key)
        if row is None:
            raise KeyError(key)
        return row

    def __setitem__(self, key, value):
        self._rows.set_in_session(self._db, key, value)

    def __delitem__(self, key):
        raise NotImplementedError

    def __iter__(self):
        raise NotImplementedError

    def __len__(self):
        raise NotImplementedError


@contextmanager
def _operator_action(operator, action: str) -> Iterator[dict[str, Any]]:
    # Failures are recorded after the rollback; success rows join the request transaction.
    target: dict[str, Any] = {}
    try:
        yield target
    except Exception as exc:
        append_platform_operator_audit(actor_subject=operator.subject, action=action,
            outcome='denied' if isinstance(exc, HTTPException) and exc.status_code < 500 else 'error',
            target_tenant_id=target.get('tenant_id'))
        raise


def _library(operator, target: dict[str, Any]) -> UserContext:
    with SessionLocal() as db:
        library = library_organization(db)
        target['tenant_id'] = library.id
        return UserContext(role='admin', user_id=operator.subject, organization_id=library.id, org_slug=library.slug)


def _lock_organization(db, tenant_id: str) -> None:
    db.scalar(select(OrganizationModel.id).where(OrganizationModel.id == tenant_id).with_for_update())


def _revision(db, tenant_id: str, family_id: UUID, version: int | None = None) -> ScenarioRevisionModel | None:
    query = select(ScenarioRevisionModel).where(ScenarioRevisionModel.tenant_id == tenant_id,
                                                ScenarioRevisionModel.task_family_id == str(family_id))
    if version is not None:
        query = query.where(ScenarioRevisionModel.version == version)
    return db.scalar(query.order_by(ScenarioRevisionModel.version.desc()).limit(1))


def _status(family) -> Literal['published', 'draft']:
    return 'published' if family.status == 'published' else 'draft'


def _drop_memory_chunks(db, tenant_id: str, sources: list[tuple[str, str]]) -> None:
    """Projection rewrites chunks 0..n-1 only, so drop the old set: shorter text must leave no retrievable tail."""
    entries = select(MemoryEntryModel.id).where(MemoryEntryModel.tenant_id == tenant_id, or_(*(
        and_(MemoryEntryModel.source_entity_type == kind, MemoryEntryModel.source_entity_id == entity_id)
        for kind, entity_id in sources)))
    db.execute(delete(MemoryChunkModel).where(MemoryChunkModel.tenant_id == tenant_id,
                                              MemoryChunkModel.memory_entry_id.in_(entries)))


def _write(db, built: BuiltScenario, user: UserContext, *, change_reason: str, quality_signal=None) -> None:
    store.business_context_packs.set_in_session(db, built.context_pack.id, built.context_pack.model_dump(mode='json'))
    for pack in built.packs.values():
        store.source_packs.set_in_session(db, pack.id, pack.model_dump(mode='json'))
    store.cases.set_in_session(db, built.case.id, built.case.model_dump(mode='json'))
    store.rubrics.set_in_session(db, built.rubric.id, built.rubric_payload)
    store.task_families.set_in_session(db, built.family.id, task_family_row(built.family))
    # The projections that pack creation and publish run today, moved into this transaction.
    sources = [('business_context_pack', str(built.context_pack.id))]
    if built.published:
        sources += [('case_spec', str(built.case.id)), ('task_family', str(built.family.id)), ('rubric', str(built.rubric.id))]
        if quality_signal is not None:
            sources.append(('task_quality_signal', str(built.family.id)))
    _drop_memory_chunks(db, user.tenant_id, sources)
    memory = MemoryProjectionService(entry_store=_SessionRows(db, store.memory_entries),
                                     chunk_store=_SessionRows(db, store.memory_chunks))
    memory.project_business_context_pack(built.context_pack, created_by=user.user_id, reviewed_by=None,
                                         change_reason=change_reason)
    if built.published:
        memory.project_case_bundle(case_payload=built.case, task_family=built.family, rubric=built.rubric,
                                   quality_signal=quality_signal)


def _append(db, user: UserContext, family_id, version: int, bundle: dict[str, Any], bundle_digest: str, **extra) -> None:
    db.add(ScenarioRevisionModel(id=str(uuid4()), tenant_id=user.tenant_id, task_family_id=str(family_id), version=version,
        digest=bundle_digest, bundle=canonical_bytes(bundle).decode('utf-8'), actor_subject=user.user_id, **extra))
    db.flush()


def _tenant_audit(db, user: UserContext, action: str, family_id, metadata: dict[str, Any]) -> None:
    store.audit_logs.append_in_session(db, AuditLog(tenant_id=user.tenant_id, actor_role='operator', action=action,
        resource_type='task_family', resource_id=str(family_id),
        metadata={**metadata, 'operator_subject': user.user_id}).model_dump(mode='json'))


def import_bundle(operator, payload: ScenarioBundleImportRequest, idempotency_key: str) -> tuple[ScenarioBundleImportResponse, bool]:
    """Create, publish (when the bundle has publish settings) and register a scenario; return (result, created).

    A dry run returns what the import would return, or its refusal. It creates no scenario, revision, idempotency
    record or success audit row; a refusal records 'denied', as a refused push or revert does.
    """
    dry_run = payload.dry_run
    with _operator_action(operator, 'scenario_bundle_import') as target:
        user = _library(operator, target)
        if payload.organization_id:
            with SessionLocal() as db:
                if registered_organization(db, payload.organization_id).is_scenario_library:
                    raise bundle_error('scenario_unavailable', 'Scenario is unavailable to this organization.', 409)
        bundle = payload.bundle.model_dump(mode='json')
        bundle_digest = digest(bundle)
        # The whole request is fingerprinted: a replay must repeat the slug, availability and organization too.
        # dry_run is not: a dry run predicts the import that sends the same key, and stored fingerprints stay valid.
        fingerprint = digest(payload.model_dump(mode='json', exclude={'dry_run'}))
        try:
            with operator_target(operator, user.tenant_id), shared_portal_session(user.tenant_id, write=True) as db:
                _lock_organization(db, user.tenant_id)
                prior = db.scalar(select(ScenarioRevisionModel).where(ScenarioRevisionModel.tenant_id == user.tenant_id,
                    ScenarioRevisionModel.import_idempotency_key == idempotency_key))
                if prior is not None:
                    if prior.import_fingerprint != fingerprint:
                        raise bundle_error('idempotency_key_reused', 'Idempotency key was used with a different import request.', 409)
                    if not dry_run:
                        append_operator_audit_in_session(db, actor_subject=user.user_id, action='scenario_bundle_import',
                                                         outcome='success', target_tenant_id=user.tenant_id)
                    status: Literal['published', 'draft'] = (
                        'draft' if json.loads(prior.bundle)['publish'] is None else 'published')
                    return ScenarioBundleImportResponse(scenario_id=prior.task_family_id, slug=payload.slug,
                        status=status, version=prior.version, digest=prior.digest, dry_run=dry_run), False
                if db.scalar(select(ScenarioRegistrationModel.id).where(ScenarioRegistrationModel.slug == payload.slug)):
                    raise bundle_error('scenario_slug_taken', 'Scenario slug already registered.', 409)
                built = build_scenario_content(bundle, user=user, version=1, bundle_digest=bundle_digest,
                                               refuse_unknown_flow_keys=True)
                _check_unit_label(db, user.tenant_id, built)
                if dry_run:
                    return ScenarioBundleImportResponse(scenario_id=None, slug=payload.slug, status=_status(built.family),
                                                        version=1, digest=bundle_digest, dry_run=True), False
                _write(db, built, user, change_reason='pack_created')
                _append(db, user, built.family.id, 1, bundle, bundle_digest,
                        import_idempotency_key=idempotency_key, import_fingerprint=fingerprint)
                db.add(ScenarioRegistrationModel(id=str(built.family.id), library_tenant_id=user.tenant_id,
                    slug=payload.slug, availability=payload.availability, organization_id=payload.organization_id))
                db.flush()
                _tenant_audit(db, user, 'scenario_bundle_import', built.family.id,
                              {'version': 1, 'digest': bundle_digest, 'slug': payload.slug})
                for action in ('scenario_bundle_import', 'scenario_register'):
                    append_operator_audit_in_session(db, actor_subject=user.user_id, action=action, outcome='success',
                                                     target_tenant_id=user.tenant_id)
                return ScenarioBundleImportResponse(scenario_id=str(built.family.id), slug=payload.slug,
                    status=_status(built.family), version=1, digest=bundle_digest, dry_run=False), True
        except IntegrityError as exc:
            # The registration route does not take the organization lock, so a slug race ends here.
            if 'slug' not in str(exc.orig):
                raise
            raise bundle_error('scenario_slug_taken', 'Scenario slug already registered.', 409) from None


def push_bundle(operator, scenario_id: UUID, *, expected_version: int, dry_run: bool,
                bundle: ScenarioBundle | None = None, revert_to: int | None = None) -> ScenarioBundlePushResponse:
    """Replace a bundle-managed scenario's content as one new revision; revert pushes a stored revision."""
    action = 'scenario_bundle_revert' if revert_to is not None else 'scenario_bundle_push'
    with _operator_action(operator, action) as target:
        user = _library(operator, target)
        with operator_target(operator, user.tenant_id), shared_portal_session(user.tenant_id, write=True) as db:
            # Lock order: organization, registration, family, then tenant audit, then operator audit.
            _lock_organization(db, user.tenant_id)
            db.scalar(select(ScenarioRegistrationModel.id).where(ScenarioRegistrationModel.id == str(scenario_id)).with_for_update())
            current = load_family_content(store, db, scenario_id, tenant_id=user.tenant_id, for_update=True)
            if current is None:
                raise HTTPException(404, 'Scenario not found')
            latest = _revision(db, user.tenant_id, scenario_id)
            if latest is None:
                raise bundle_error('scenario_not_bundle_managed', 'Scenario has no bundle revisions; import it as a new scenario.', 409)
            if current.family.template_lifecycle_status == 'archived':
                raise bundle_error('scenario_retired', 'Scenario is retired.', 409)
            rubric = current.rubrics.get(current.family.rubric_id)
            if rubric is not None and rubric.get('owner_tenant_id') is None:
                # A global rubric is shared by every tenant; a push must not rewrite or re-own it.
                raise bundle_error('scenario_rubric_global',
                                   'Scenario uses a global rubric, which a push cannot change; contact the platform owner.', 409)
            from_version = current.family.version
            if from_version != expected_version:
                raise HTTPException(409, {'error_code': 'stale_version', 'current_version': from_version,
                    'detail': f'Scenario is at version {from_version}; pull it and apply your change again.'})
            if revert_to is not None:
                source = _revision(db, user.tenant_id, scenario_id, revert_to)
                if source is None:
                    raise bundle_error('scenario_revision_not_found', f'Scenario has no revision {revert_to}.', 404)
                submitted = json.loads(source.bundle)
            else:
                assert bundle is not None
                submitted = bundle.model_dump(mode='json')
            new_digest = digest(submitted)
            # Only an applied change writes a success row; refusals still record 'denied' after rollback.
            if new_digest == latest.digest:
                return ScenarioBundlePushResponse(scenario_id=str(scenario_id), applied=False, unchanged=True,
                    dry_run=dry_run, from_version=from_version, version=from_version, digest=new_digest,
                    status=_status(current.family), diff=[])
            if current.family.status == 'published' and submitted['publish'] is None:
                raise bundle_error('unpublish_not_supported', 'A published scenario cannot return to draft; retire it instead.')
            previous = json.loads(latest.bundle)
            context_row = (store.business_context_packs.get_in_session(db, current.case.context_pack_id)
                           if current.case.context_pack_id else None)
            # A revert uses the stored-read flow model, including the retired look alias and ignored keys.
            built = build_scenario_content(submitted, user=user, version=from_version + 1, bundle_digest=new_digest,
                refuse_unknown_flow_keys=revert_to is None,
                existing=current, existing_context=BusinessContextPack.model_validate(context_row) if context_row else None)
            _check_unit_label(db, user.tenant_id, built)
            blocking = open_runs_blocking(db, user.tenant_id, scenario_id, [a.key for a in built.family.flow_config.attempts])
            if blocking:
                raise bundle_error('attempts_in_open_runs', 'Open runs use attempts this bundle removes: ' + ', '.join(blocking), 409)
            response = ScenarioBundlePushResponse(scenario_id=str(scenario_id), applied=not dry_run, unchanged=False,
                dry_run=dry_run, from_version=from_version, version=from_version + 1, digest=new_digest,
                status=_status(built.family),
                diff=[ScenarioBundleChange.model_validate(change) for change in bundle_diff(previous, submitted)])
            if not dry_run:
                quality = store.task_quality_signals.get_in_session(db, scenario_id)
                _write(db, built, user, change_reason='scenario_bundle_push',
                       quality_signal=TaskQualitySignal.model_validate(quality) if isinstance(quality, dict) else None)
                _append(db, user, scenario_id, from_version + 1, submitted, new_digest, reverted_from_version=revert_to)
            response.follow_latest, response.follow_latest_skipped = sync_follow_latest(
                db, built, library_id=user.tenant_id, actor=user.user_id, dry_run=dry_run)
            if not dry_run:
                _tenant_audit(db, user, action, scenario_id, {'from_version': from_version, 'version': from_version + 1,
                              'digest': new_digest, 'reverted_from_version': revert_to})
                append_operator_audit_in_session(db, actor_subject=user.user_id, action=action, outcome='success',
                                                 target_tenant_id=user.tenant_id)
            return response


@contextmanager
def _read_revisions(operator, action: str) -> Iterator[tuple[Any, str]]:
    with _operator_action(operator, action) as target:
        user = _library(operator, target)
        with operator_target(operator, user.tenant_id), get_session_for_current_tenant() as db:
            yield db, user.tenant_id
    append_platform_operator_audit(actor_subject=operator.subject, action=action, outcome='success',
                                   target_tenant_id=target['tenant_id'])


def export_bundle(operator, scenario_id: UUID, version: int | None = None) -> ScenarioBundleExport:
    with _read_revisions(operator, 'scenario_bundle_export') as (db, tenant_id):
        row = _revision(db, tenant_id, scenario_id, version)
        if row is None:
            raise bundle_error('scenario_revision_not_found', 'Scenario has no such bundle revision.', 404)
        read = ScenarioRevisionRead.model_validate(row, from_attributes=True)
        result = ScenarioBundleExport(scenario_id=str(scenario_id), bundle=json.loads(row.bundle), **read.model_dump())
    return result


def list_revisions(operator, scenario_id: UUID) -> ScenarioRevisionListResponse:
    with _read_revisions(operator, 'scenario_bundle_revisions_read') as (db, tenant_id):
        rows = db.scalars(select(ScenarioRevisionModel).where(ScenarioRevisionModel.tenant_id == tenant_id,
            ScenarioRevisionModel.task_family_id == str(scenario_id)).order_by(ScenarioRevisionModel.version)).all()
        if not rows:
            raise bundle_error('scenario_revision_not_found', 'Scenario has no bundle revisions.', 404)
        result = ScenarioRevisionListResponse(items=[ScenarioRevisionRead.model_validate(row, from_attributes=True) for row in rows])
    return result
