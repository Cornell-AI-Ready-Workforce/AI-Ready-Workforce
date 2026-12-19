"""Resolve family components in one tenant-routed transaction."""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.schemas.cases import CaseSpec
from app.schemas.source_packs import SourcePack
from app.schemas.task_families import TaskFamily


@dataclass
class FamilyContent:
    family: TaskFamily
    case: CaseSpec
    packs: dict[UUID, SourcePack]
    rubrics: dict[UUID, dict[str, Any]]


def load_family_content(store, db, family_id: UUID, *, tenant_id: str, for_update=False) -> FamilyContent | None:
    row = store.task_families.get_in_session(db, family_id, for_update=for_update)
    if row is None or row["tenant_id"] != tenant_id:
        return None
    family = TaskFamily.model_validate(row)
    case_row = store.cases.get_in_session(db, family.case_id)
    if case_row is None:
        return None
    case = CaseSpec.model_validate(case_row)
    if case.tenant_id != tenant_id:
        return None
    pack_ids = {attempt.source_pack_id for attempt in family.flow_config.attempts}
    pack_ids.add(case.source_pack_id)
    packs = {}
    for pack_id in pack_ids - {None}:
        payload = store.source_packs.get_in_session(db, pack_id)
        if payload is not None:
            packs[pack_id] = SourcePack.model_validate(payload)
    rubric_ids = {family.rubric_id, *(attempt.rubric_id for attempt in family.flow_config.attempts)}
    rubrics = {}
    for rubric_id in rubric_ids - {None}:
        payload = store.rubrics.get_in_session(db, rubric_id)
        if payload is not None:
            rubrics[rubric_id] = payload
    return FamilyContent(family=family, case=case, packs=packs, rubrics=rubrics)


def load_catalog_content(store, db, family_ids, tenant_id):
    """Only historical protocols read dimensions from the authoring rubric."""
    families = {str(row["id"]): TaskFamily.model_validate(row)
                for row in store.task_families.get_many_in_session(db, family_ids) if row["tenant_id"] == tenant_id}
    cases = {case.id: case for row in store.cases.get_many_in_session(db, (f.case_id for f in families.values()))
             if (case := CaseSpec.model_validate(row)).tenant_id == tenant_id}
    historical = [family for family in families.values() if family.flow_config.scoring_protocol != "steps_v1"]
    rubric_ids = {family.rubric_id for family in historical}
    rubric_ids.update(attempt.rubric_id for family in historical for attempt in family.flow_config.attempts)
    rubrics = {UUID(str(row["id"])): row for row in store.rubrics.get_many_in_session(db, rubric_ids - {None})}
    for key in family_ids:
        family = families[key]
        yield FamilyContent(family, cases[family.case_id], {}, rubrics)
