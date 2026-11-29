"""Transport retries preserve server delays and sanitize exception diagnostics."""

import json
import threading
import urllib.error

import pytest
from test_step_scorer import Response

from aiw_scoring import step_scorer_http as http
from aiw_scoring.step_scorer_retry import AttemptBudget


@pytest.mark.parametrize("failure", ["timeout", "503", "reset"])
def test_transport_retry_policy(monkeypatch, failure):
    requests, waits, records, stops = [], [], [], []
    event = threading.Event()
    monkeypatch.setattr(event, "wait", lambda delay: waits.append(delay) or False)
    monkeypatch.setattr(http, "uniform", lambda low, high: high / 2)

    def respond(request, **kw):
        requests.append(request)
        if len(requests) <= 3:
            if failure == "503":
                raise urllib.error.HTTPError(
                    "https://synthetic.invalid",
                    int(failure),
                    "PRIVATE",
                    {"Retry-After": "90"},
                    None,
                )
            reason = (
                TimeoutError("PRIVATE") if failure == "timeout" else ConnectionResetError("PRIVATE")
            )
            raise urllib.error.URLError(reason)
        return Response(b'{"choices":[{"message":{"content":"{}"}}]}')

    monkeypatch.setattr(http.urllib.request, "urlopen", respond)
    row, _, accepted = http.request_json(
        "https://synthetic.invalid",
        "stub",
        model="synthetic",
        effort="high",
        schema_name="synthetic",
        schema={},
        messages=[],
        triple=("synthetic", "description", 1),
        kind="initial",
        queued_at=None,
        record=lambda row: records.append(dict(row)),
        validate=lambda content: ({}, []),
        cancelled=event,
        attempt_finished=lambda failed, fatal: stops.append(fatal),
        budget=AttemptBudget(),
    )
    records.append(row)
    assert len(requests) == (2 if failure == "timeout" else 4)
    assert accepted == (None if failure == "timeout" else {})
    assert waits == (
        [2.5] if failure == "timeout" else [60, 60, 60] if failure == "503" else [2.5, 5, 10]
    )
    if failure == "timeout":
        assert all(
            r["errors"] == [{"field": "$http", "error": "transport:TimeoutError"}] for r in records
        )
    assert "PRIVATE" not in json.dumps(records)
