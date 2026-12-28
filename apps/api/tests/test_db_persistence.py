from helpers import (
    create_validated_case,
)

from app.db.session import SessionLocal
from app.models.instruments import CaseSpecModel


def test_case_create_persists_to_database(client, admin_headers):
    response = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "DB Persisted Case",
            "scenario": "Check persistence",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    assert response.status_code == 201
    case_id = response.json()["id"]

    with SessionLocal() as db:
        row = db.get(CaseSpecModel, case_id)
        assert row is not None
        assert row.tenant_id == "tenant_a"
