"""Phase 1.2 expand — case-derived stores auto-resolve tenant_id on insert.

task_families and case_datasets carry case_id and resolve tenant_id from
case_specs.tenant_id. Mirrors the pattern in
test_phase_1_2_session_derived_tenant_population.py.
"""

from __future__ import annotations

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.instruments import CaseDatasetModel, TaskFamilyModel
from app.repositories.store import store


def _seed_case(client, admin_headers, reviewer_headers) -> str:
    from tests.resource_bootstrap import bootstrap_resources

    ids = bootstrap_resources(client, admin_headers, reviewer_headers)
    return ids["case_id"]


def test_task_family_setitem_resolves_tenant_id(client, admin_headers, reviewer_headers):
    case_id = _seed_case(client, admin_headers, reviewer_headers)
    task_family_id = "00000000-0000-0000-0000-000000fa1110"
    store.task_families[task_family_id] = {
        "id": task_family_id,
        "case_id": case_id,
        "variants": [],
        "rubric_id": "00000000-0000-0000-0000-0000000ab999",
        "status": "draft",
        "version": 1,
        "generation_diagnostics": {},
        "scoring_config": {},
    }
    with SessionLocal() as db:
        row = db.execute(
            select(TaskFamilyModel).where(TaskFamilyModel.id == task_family_id)
        ).scalar_one()
    assert row.tenant_id == "tenant_a"


def test_case_dataset_setitem_resolves_tenant_id(client, admin_headers, reviewer_headers):
    case_id = _seed_case(client, admin_headers, reviewer_headers)
    dataset_id = "00000000-0000-0000-0000-000000ca2220"
    store.case_datasets[dataset_id] = {
        "id": dataset_id,
        "case_id": case_id,
        "name": "test_dataset",
        "description": "",
        "row_count": 0,
        "file_path": "/tmp/x.csv",
        "schema_json": {},
        "precomputed_queries": [],
    }
    with SessionLocal() as db:
        row = db.execute(
            select(CaseDatasetModel).where(CaseDatasetModel.id == dataset_id)
        ).scalar_one()
    assert row.tenant_id == "tenant_a"
