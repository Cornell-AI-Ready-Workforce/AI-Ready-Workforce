"""The batch driver must finish the steps_v1 post-submit lifecycle."""

import asyncio
from collections import Counter
import json

import httpx
import pytest

from scripts import workspace_load


@pytest.mark.parametrize("state,expected", [
    ("ok", None),
    ("no_chat", None),
    ("unknown_arm", "debrief_shape_unknown"),
    ("rewritten", None),
    ("pending", "score_deadline"),
    ("failed", "feedback_failed"),
    ("unknown_protocol", "debrief_shape_unknown"),
    ("missing_check", "debrief_shape_unknown"),
    ("unknown_check", "debrief_shape_unknown"),
    ("malformed_check", "debrief_shape_unknown"),
    ("score_failed", "score_failed"),
    ("chat_unavailable", "feedback_chat_unavailable"),
    ("chat_failed", "feedback_chat_failed"),
    ("withheld", "feedback_withheld"),
    ("retired", "scoring_protocol_retired"),
    ("not_found", "debrief_read_failed"),
    ("unavailable", None),
    ("unavailable_invalid_json", None),
    ("invalid_json", "debrief_read_failed"),
    ("disconnected", None),
    ("unavailable_until_deadline", "score_deadline"),
    ("disconnected_until_deadline", "score_deadline"),
    ("forbidden", "debrief_read_failed"),
])
def test_batch_finishes_steps_feedback_without_a_summary_strip(monkeypatch, state, expected):
    from scripts.seed_qa_session import SYNTHETIC_QA_BODY

    seen = Counter()
    submitted = []
    writes = []

    def respond(request):
        path = request.url.path
        route = path.rsplit("/", 1)[-1]
        seen[request.method, route] += 1
        if request.method == "POST":
            writes.append(route)
        status, body = 200, {}
        if route == "assessment-study-entry":
            status, body = 201, {"start_url": "http://localhost/start?token=first"}
        elif route == "assessment-launch":
            token = json.loads(request.content)["token"]
            status, body = 201, {"session_id": token, "access_token": "synthetic"}
        elif route == "pause":
            assert path == "/v1/sessions/next/timebox/pause"
            body = {"timebox_state": "paused"}
        elif route == "events":
            status = 202
        elif route == "progress":
            body = {"deliverables": []}
        elif route == "debrief":
            if state == "pending" or seen["GET", route] <= 2:
                detail = "self_assessment_required" if seen["GET", route] == 2 else "Assessment feedback is not ready yet."
                return httpx.Response(409, json={"detail": detail})
            if state in {"withheld", "retired", "not_found", "forbidden"}:
                status, code = {"withheld": (409, "feedback_withheld"), "retired": (409, "scoring_protocol_retired"),
                                "not_found": (404, "not_found"), "forbidden": (403, "forbidden")}[state]
                return httpx.Response(status, json={"detail": code, "error_code": code})
            if state == "unavailable_until_deadline" or (state == "unavailable" and seen["GET", route] == 3):
                return httpx.Response(503, json={"error_code": "database_statement_timeout"})
            if state == "unavailable_invalid_json" and seen["GET", route] == 3:
                return httpx.Response(503, content=b"not JSON")
            if state == "invalid_json":
                return httpx.Response(200, content=b"not JSON")
            if state == "disconnected_until_deadline" or (state == "disconnected" and seen["GET", route] == 3):
                raise httpx.RemoteProtocolError("synthetic transport failure")
            body = dict(scoring_protocol="steps_v1", summary_strip=None,
                        card_check={"status": state if state in {"ok", "rewritten", "failed"} else "ok"},
                        feedback_condition={"no_chat": "ai_feedback", "unknown_arm": "unknown"}.get(
                            state, "ai_feedback_chat"),
                        feedback_chat={"available": state != "chat_unavailable"},
                        next_attempt_start_url="http://localhost/start?token=next")
            if state == "unknown_protocol":
                body["scoring_protocol"] = "unknown"
            elif state == "missing_check":
                del body["card_check"]
            elif state == "unknown_check":
                body["card_check"]["status"] = "unknown"
            elif state == "malformed_check":
                body["card_check"]["status"] = []
        elif route == "scoring-job":
            body = {"status": "failed_permanent" if state == "score_failed" else "completed"}
        elif route == "feedback-chat":
            body = dict(available=state != "chat_unavailable", suggestion_chips=[SYNTHETIC_QA_BODY], messages=[])
            if seen["POST", "messages"]:
                reply_status = "failed" if state == "chat_failed" else (
                    "pending" if seen["GET", route] == 2 else "delivered")
                body["messages"] = [{"id": "reply", "status": reply_status}]
        elif path.endswith("/feedback-chat/messages"):
            submitted.append(json.loads(request.content)["text"])
            status, body = 202, {"reply": {"id": "reply"}}
        elif request.method == "POST" and route in {"self-assessment", "self-reflection", "feedback-reaction"}:
            status = 201
        else:
            assert route in {"ready", "conversation", "artifacts", "submit", "self-assessment"}
        return httpx.Response(status, json=body)

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **kwargs:
                        client(*args, transport=httpx.MockTransport(respond), **kwargs))
    report = asyncio.run(asyncio.wait_for(workspace_load.run_batch_load(
        "http://localhost", [{"study_entry": {}}], active_seconds=0, launch_seconds=0,
        post_poll_seconds=.001, chat_poll_seconds=.001,
        score_deadline_seconds=.05 if state in {"pending", "unavailable_until_deadline", "disconnected_until_deadline"} else 1,
    ), timeout=2))
    if state in {"withheld", "retired", "not_found", "forbidden", "invalid_json", "unavailable", "disconnected",
                 "unavailable_invalid_json", "unavailable_until_deadline", "disconnected_until_deadline"}:
        assert set(report["errors_by_route"]) == {"debrief"}
        errors = sum(report["errors_by_route"]["debrief"].values())
        assert errors >= 1 if state.endswith("until_deadline") else errors == 1
    else:
        assert report["errors_by_route"] == {}
    if expected is None:
        assert report["completed"] == 1 and report["lifecycle_failures"] == {}
        chat = state != "no_chat"
        assert submitted == ([SYNTHETIC_QA_BODY] if chat else [])
        assert writes == ["assessment-study-entry", "assessment-launch", "events", "submit", "self-assessment",
                          *(["messages"] if chat else []), "self-reflection", "feedback-reaction",
                          "assessment-launch", "pause"]
        transient = state in {"unavailable", "unavailable_invalid_json", "disconnected"}
        assert seen["GET", "debrief"] == (4 if transient else 3)
        if transient:
            assert "request_errors" in report["failures"] and report["passed"] is False
            error = {"unavailable": "503:database_statement_timeout", "unavailable_invalid_json": "503:invalid_json",
                     "disconnected": "transport:RemoteProtocolError"}[state]
            assert report["errors_by_route"]["debrief"] == {error: 1}
        assert seen["GET", "feedback-chat"] == (3 if chat else 0)
        assert seen["POST", "self-reflection"] == seen["POST", "feedback-reaction"] == 1
        assert seen["POST", "assessment-launch"] == 2
        assert seen["POST", "pause"] == 1
    else:
        assert report["completed"] == 0 and report["lifecycle_failures"] == {expected: 1}
        if state in {"pending", "unavailable_until_deadline", "disconnected_until_deadline"}:
            assert seen["GET", "debrief"] >= 1
        else:
            assert seen["GET", "debrief"] == (1 if state == "score_failed" else 3)
        assert seen["POST", "self-reflection"] == seen["POST", "feedback-reaction"] == 0
        assert seen["POST", "assessment-launch"] == 1


@pytest.mark.parametrize("condition", ["ai_feedback", "ai_feedback_chat"])
def test_history_chat_follows_debrief(monkeypatch, condition):
    from scripts import seed_scale
    calls = []
    monkeypatch.setattr(seed_scale.workload, "debrief", lambda *args: {"feedback_condition": condition})
    monkeypatch.setattr(seed_scale.workload, "feedback_chat", lambda *args: calls.append("chat"))
    monkeypatch.setattr(seed_scale.workload, "score", lambda *args: calls.append("drain"))
    seed_scale.seed_feedback(None, {})
    assert calls == (["chat", "drain"] if condition == "ai_feedback_chat" else [])
