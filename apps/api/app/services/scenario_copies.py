"""Create frozen tenant copies and retain their library provenance."""
from uuid import UUID, uuid4
from fastapi import HTTPException
from app.models.assessments import ScenarioCopyModel
from app.repositories.store import store
from app.schemas.task_families import TaskFamilyPublishRequest, task_family_row


def _copy_content(db, content, tenant_id):
    # Remap all component references together; no copied row can point into the library tenant.
    import json
    ids = {str(value): str(uuid4()) for value in [content.family.id, content.case.id, *content.packs, *content.rubrics]}
    ids.update({str(variant.id): str(uuid4()) for variant in content.family.variants})

    def remap(value):
        if isinstance(value, dict):
            return {key: remap(item) for key, item in value.items()}
        if isinstance(value, list):
            return [remap(item) for item in value]
        return ids.get(value, value) if isinstance(value, str) else value

    def write(repository, payload):
        payload = remap(json.loads(json.dumps(payload, default=str)))
        payload['tenant_id'] = tenant_id
        if repository is store.rubrics:
            payload['owner_tenant_id'] = tenant_id
        repository.set_in_session(db, UUID(payload['id']), payload)
        db.flush()
        return payload

    for pack in content.packs.values():
        write(store.source_packs, pack.model_dump(mode='json'))
    for rubric in content.rubrics.values():
        write(store.rubrics, rubric)
    case = content.case.model_dump(mode='json')
    # Context packs are generation inputs; the frozen case and materials are the assessment instrument.
    case['context_pack_id'] = None
    write(store.cases, case)
    family = write(store.task_families, task_family_row(content.family))
    return UUID(family['id'])


def _require_publication(content):
    from app.services.family_publication import validated_publication

    try:
        validated_publication(content.family, content.case, TaskFamilyPublishRequest(
            validity_review=content.family.validity_review, governance_policy=content.family.governance_policy), content=content)
    except HTTPException as exc:
        if exc.status_code not in (400, 409):
            raise
        raise HTTPException(409, {'error_code': 'scenario_publication_invalid',
            'detail': 'Scenario publication checks failed.'}) from None


def record_copy(db, assignment, *, family_version=None, created_by=None):
    key = (assignment.tenant_id, assignment.task_family_id)
    if db.get(ScenarioCopyModel, key) is None:
        db.add(ScenarioCopyModel(tenant_id=assignment.tenant_id, task_family_id=assignment.task_family_id,
            assignment_id=assignment.id, source_version=assignment.source_version,
            family_version=assignment.source_version if family_version is None else family_version,
            created_by=created_by or assignment.assigned_by))
        db.flush()
