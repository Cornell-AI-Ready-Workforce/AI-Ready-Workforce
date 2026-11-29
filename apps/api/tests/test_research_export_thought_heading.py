"""Research export 1.9: the raw llm_calls record carries thought_heading (L530; synthetic data only)."""

from __future__ import annotations

import json
from uuid import uuid4

import pytest

from research_export_helpers import export_job, research_export_storage  # noqa: F401

from app.db.session import SessionLocal
from app.models.model_calls import LLMCallRecordModel
from test_ws19_research_exports import _archive, _jsonl, _seed_attempt_pair

pytestmark = pytest.mark.usefixtures("research_export_storage")


def test_raw_llm_calls_export_the_thought_heading(client, admin_headers):
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    with SessionLocal.begin() as db:
        for record_id, heading in (("call-with-heading", "Revising Budget Allocation"), ("call-without-heading", None)):
            db.add(LLMCallRecordModel(
                id=record_id, tenant_id="tenant_a", agent_type="assistant", provider="litellm",
                model_id_called="assistant-alias", model_id_served="assistant-served",
                purpose="candidate_workspace_assistant_turn", session_id=session_ids[0], assistant_turn_id=str(uuid4()),
                step_index=0, request_fingerprint="a" * 64, request_params={}, raw_response_body="{}",
                latency_ms=100, thought_heading=heading,
            ))

    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/raw", headers=admin_headers)

    assert response.status_code == 200, response.text
    with _archive(response) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        columns = json.loads(archive.read("schema/records.json"))["llm_calls"]["columns"]
        rows = {row["id"]: row for row in _jsonl(archive, "records/llm_calls.jsonl")}
    assert manifest["export_schema_version"] == "1.11"
    assert columns["thought_heading"] == "VARCHAR(160)"
    assert rows["call-with-heading"]["thought_heading"] == "Revising Budget Allocation"
    assert rows["call-without-heading"]["thought_heading"] is None
