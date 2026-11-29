"""Only routing metadata is logged; fallback answers cannot enter scoring."""

import json
import threading

import pytest
from test_step_scorer import Response

from aiw_scoring.step_scorer_http import request_json


@pytest.mark.parametrize(
    "usage",
    [[1], "malformed", {"completion_tokens_details": [1]}, {"completion_tokens_details": "bad"}],
)
def test_malformed_usage_keeps_baseline_rejection(monkeypatch, usage):
    envelope = dict(usage=usage, choices=[dict(message=dict(content="{}"))])
    monkeypatch.setattr(
        "urllib.request.urlopen", lambda *a, **kw: Response(json.dumps(envelope).encode())
    )
    validations = []
    row, content, accepted = request_json(
        "https://synthetic.invalid",
        "stub",
        model="route",
        effort="high",
        schema_name="description_steps",
        schema={},
        messages=[],
        triple=("synthetic", "description", 1),
        kind="initial",
        queued_at=None,
        record=lambda row: None,
        validate=lambda content: validations.append(content) or ({}, []),
    )
    assert content is accepted is None
    assert validations == []
    assert row["errors"] == [dict(field="$response", error="invalid_response")]


@pytest.mark.parametrize("fallbacks", [0, 1])
def test_call_metadata_and_fallback_retry(monkeypatch, fallbacks):
    from aiw_scoring import step_scorer_http as http

    records, validations, outcomes, requests = [], [], [], []

    def respond(request, **kw):
        requests.append(request)
        response = Response(
            json.dumps(
                dict(
                    model="provider-version",
                    choices=[dict(message=dict(content="{}"), finish_reason="length")],
                    usage=dict(
                        prompt_tokens=10,
                        prompt_tokens_details=dict(cached_tokens=7, secret="PRIVATE"),
                    ),
                )
            ).encode()
        )
        response.headers = {
            "x-litellm-call-id": f"call-{len(requests)}",
            "x-litellm-attempted-retries": "2",
            "x-litellm-attempted-fallbacks": str(fallbacks if len(requests) == 1 else 0),
            "x-litellm-model-group": "intended-route",
            "x-litellm-model-api-base": "PRIVATE_HOST",
            "Authorization": "PRIVATE_KEY",
        }
        return response

    monkeypatch.setattr(http.urllib.request, "urlopen", respond)
    event = threading.Event()
    monkeypatch.setattr(event, "wait", lambda _: False)
    row, content, accepted = request_json(
        "https://synthetic.invalid",
        "stub",
        model="route",
        effort="high",
        schema_name="description_steps",
        schema={},
        messages=[],
        triple=("synthetic", "description", 1),
        kind="initial",
        queued_at=None,
        record=lambda r: records.append(dict(r)),
        validate=lambda content: validations.append(content) or ({}, []),
        cancelled=event,
        attempt_finished=lambda failed, fatal: outcomes.append((failed, fatal)),
    )
    assert len(requests) == 1 + fallbacks
    assert validations == ["{}"] and accepted == {}
    assert row["usage"]["prompt_tokens_details"] == dict(cached_tokens=7)
    assert row["finish_reason"] == "length"
    assert row["headers"] == {
        "x-litellm-call-id": f"call-{1 + fallbacks}",
        "x-litellm-attempted-retries": "2",
        "x-litellm-attempted-fallbacks": "0",
        "x-litellm-model-group": "intended-route",
    }
    assert "PRIVATE" not in json.dumps(records + [row])
    assert outcomes == ([(True, None), (False, None)] if fallbacks else [(False, None)])
    if fallbacks:
        retry = next(r for r in records if r["result"] == "retry")
        assert retry["errors"] == [dict(field="$http", error="route_fallback")]
        assert retry["usage"]["prompt_tokens_details"]["cached_tokens"] == 7
