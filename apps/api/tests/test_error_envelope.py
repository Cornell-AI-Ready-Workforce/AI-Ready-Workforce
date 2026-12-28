import json
import logging

import pytest
from psycopg.errors import LockNotAvailable, QueryCanceled
from sqlalchemy.exc import OperationalError, TimeoutError

from app.main import app
from helpers import FIXTURE_GENERATE, create_validated_case


def test_missing_idempotency_returns_machine_readable_error(client, admin_headers):
    created = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Error envelope case",
            "scenario": "missing idempotency",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    assert created.status_code == 201
    case_id = created.json()["id"]

    response = client.post(f"/v1/cases/{case_id}/generate", headers=admin_headers, json=FIXTURE_GENERATE)
    assert response.status_code == 400
    payload = response.json()
    assert payload["error_code"] == "missing_idempotency_key"
    assert payload["error_detail"] == "Missing Idempotency-Key header"
    assert isinstance(payload["request_id"], str) and payload["request_id"]
    assert payload["detail"] == "Missing Idempotency-Key header"


@pytest.mark.parametrize("method", ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize("failure,code,event", [
    (TimeoutError(), "database_pool_timeout", "database_pool_timeout"),
    (OperationalError("private SQL", {}, QueryCanceled()), "database_statement_timeout", "database_query_canceled"),
    (OperationalError("private SQL", {}, LockNotAvailable()), "database_lock_timeout", "database_lock_timeout"),
])
def test_database_failure_only_marks_safe_requests_retryable(client, monkeypatch, caplog, method, failure, code, event):
    def fail():
        raise failure

    # A temporary route exercises the real middleware envelope for each HTTP method.
    monkeypatch.setattr(app.router, "routes", list(app.router.routes))
    app.add_api_route("/_test/database-failure", fail, methods=[method])
    with caplog.at_level(logging.WARNING, logger="aiw.request"):
        response = client.request(method, "/_test/database-failure")
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"
    if method != "HEAD":
        payload = response.json()
        assert payload["error_code"] == code
        assert payload.get("retryable", False) is (method == "GET")
    records = [json.loads(r.message) for r in caplog.records if r.name == "aiw.request"]
    assert len(records) == 1
    assert records[0]["event"] == event
    assert "private SQL" not in caplog.text
