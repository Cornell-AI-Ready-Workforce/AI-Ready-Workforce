import json
from urllib.parse import urlsplit
from uuid import uuid4

import pytest

from scripts import workspace_load
from workspace_load_fixture import workspace_server as workspace_server


def test_workspace_load_uses_independent_sessions_and_waits_for_every_save_before_submit(workspace_server):
    base, participants, seen, state = workspace_server
    report = workspace_load.run_load(base, participants, active_seconds=0, interval_seconds=.01)
    assert report["passed"] is True
    assert report["completed"] == 3
    assert min(state["saved_before_submit"]) == 3
    assert report["submission_spread_ms"] < 1000
    for participant in participants:
        assert seen[(participant["token"], "POST", "submit")] == 1
        assert seen[(participant["token"], "GET", "conversation")] == 1
    exported = json.dumps(report)
    assert "private" not in exported
    assert not any(p["session_id"] in exported for p in participants)


@pytest.mark.parametrize("failure", ["reject_save", "fail_job"])
def test_workspace_load_fails_closed_without_hanging_or_reporting_false_success(workspace_server, failure):
    base, participants, seen, state = workspace_server
    state[failure] = True
    report = workspace_load.run_load(base, participants, active_seconds=0, interval_seconds=.01)
    assert report["passed"] is False
    assert report["completed"] == 0
    if failure == "reject_save":
        assert not any(step == "submit" for _token, _method, step in seen)
    else:
        assert report["errors"] == {"score_failed_permanent": 3}


def test_workspace_load_rejects_reused_sessions_and_tokens_before_requests(tmp_path):
    manifest = tmp_path / "participants.json"
    row = {"session_id": str(uuid4()), "token": "private-token", "artifact_id": str(uuid4()),
           "save_contents": ["A", "B"]}
    manifest.write_text(json.dumps([row, {**row, "session_id": str(uuid4())}]))
    with pytest.raises(ValueError, match="independent"):
        workspace_load.load_participants(manifest, expected_count=2)
    manifest.write_text(json.dumps([row]))
    with pytest.raises(ValueError, match="exactly 100"):
        workspace_load.load_participants(manifest, expected_count=100)


def test_workspace_load_does_not_accept_completion_after_scoring_deadline(workspace_server):
    base, participants, _seen, state = workspace_server
    state["poll_delay"] = .1
    report = workspace_load.run_load(
        base, participants, active_seconds=0, interval_seconds=.01, score_deadline_seconds=.05,
    )
    assert report["passed"] is False
    assert report["completed"] == 0
    assert report["errors"] == {"score_deadline_exceeded": 3}


def test_workspace_load_matches_real_candidate_api_and_enqueues_scoring(
    client, reviewer_headers, candidate_headers, monkeypatch,
):
    from helpers import create_candidate_workspace_family
    from app.repositories.runtime import session_repository
    from app.services.workers import touch_worker_heartbeat

    family = create_candidate_workspace_family()
    created = client.post("/v1/sessions", headers=reviewer_headers, json={
        "task_family_id": str(family.id), "candidate_id": "candidate_1",
        "policy": {"workspace_runtime": "candidate_workspace", "assessment_mode": "assessment",
                   "raw_content_opt_in": True, "direct_edit_capability_version": "1.0"},
    })
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]
    root = f"/v1/sessions/{session_id}"
    acknowledged = client.post(f"{root}/events", headers=candidate_headers, json={
        "events": [{"event_type": "candidate_preflight_acknowledged", "payload": {}}],
    })
    assert acknowledged.status_code == 202, acknowledged.text
    progress = client.get(f"{root}/workspace/progress", headers=candidate_headers)
    assert progress.status_code == 200, progress.text
    for slot in progress.json()["deliverables"]:
        selected = client.put(
            f"{root}/workspace/deliverables/{slot['key']}/selection", headers=candidate_headers,
            json={"artifact_id": slot["eligible_artifact_ids"][0]},
        )
        assert selected.status_code == 200, selected.text
    artifacts = client.get(f"{root}/workspace/artifacts", headers=candidate_headers).json()["items"]
    artifact = next(row for row in artifacts if row["title"] == "stakeholder_note.md")
    original = artifact["latest_revision"]["content"]
    touch_worker_heartbeat("workspace-load-contract-worker")

    # Exercise the real API contracts; the HTTP transport has separate loopback tests above.
    class APITransport:
        def __init__(self):
            self.headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def request(self, method, url, timeout, **kwargs):
            return client.request(method, urlsplit(url).path, headers=self.headers, **kwargs)

    monkeypatch.setattr(workspace_load.requests, "Session", APITransport)
    report = workspace_load.run_load("http://localhost", [{
        "session_id": session_id, "artifact_id": artifact["artifact_id"],
        "token": candidate_headers["Authorization"].removeprefix("Bearer "),
        "save_contents": [original + " A", original + " B"],
    }], active_seconds=0, interval_seconds=.01, score_deadline_seconds=1)
    # No scoring worker runs in this test. Pending work must never count as completed.
    assert report["errors"] == {"score_deadline_exceeded": 1}, report
    assert report["completed"] == 0
    assert report["operations"]["workspace_save"]["count"] == 1
    assert report["operations"]["job_poll"]["count"] >= 1
    assert session_repository.get_session(session_id).status == "submitted"
    saved = client.get(f"{root}/workspace/artifacts/{artifact['artifact_id']}", headers=candidate_headers)
    assert saved.json()["latest_revision"]["content"] == original + " A"
    job = client.get(f"{root}/scoring-job", headers=candidate_headers)
    assert job.status_code == 200, job.text
    assert job.json()["status"] == "pending"


def test_batch_load_reports_product_conflict_details_and_readiness(workspace_server):
    import asyncio
    base, participants, _, state = workspace_server
    state["conversation_error"] = True
    report = asyncio.run(workspace_load.run_batch_load(base, participants, active_seconds=.1, launch_seconds=0))
    assert not report["passed"]
    count = report["routes"]["conversation"]["count"]
    assert count >= len(participants)
    assert report["errors_by_route"] == {"conversation": {"409:conflict": count}}
    assert report["error_details_by_route"] == {"conversation": {"candidate_workspace_conversation_malformed": count}}
    assert report["routes"]["ready"]["count"] >= 1


def test_batch_load_distinguishes_disconnected_transport_from_http_errors(workspace_server):
    import asyncio
    base, participants, _, state = workspace_server
    state["drop_progress"] = True
    report = asyncio.run(workspace_load.run_batch_load(base, participants, active_seconds=.1, launch_seconds=0))
    assert not report["passed"]
    count = report["routes"]["progress"]["count"]
    assert count >= len(participants)
    assert report["errors_by_route"] == {"progress": {"transport:RemoteProtocolError": count}}
    assert report["transport_errors_by_type"] == {"RemoteProtocolError": count}


def test_batch_conditional_polling_reuses_each_urls_body_and_reports_304s(workspace_server):
    import asyncio
    base, participants, _, state = workspace_server
    state["conditional"] = True
    report = asyncio.run(workspace_load.run_batch_load(
        base, participants, active_seconds=.2, launch_seconds=0, idle_poll_seconds=.02, active_poll_seconds=.02,
    ))
    assert not report["failures"]
    assert report["passed"] is None
    polls = report["conditional_polls"]["conversation"]
    assert polls["not_modified"] == state["cache_hits"] > 0
    assert polls["count"] - polls["not_modified"] == len(participants)
    assert 0 < polls["share_304"] < 1
    assert "private" not in json.dumps(report)


@pytest.mark.parametrize("transport, kind, planned_seconds, elapsed_seconds, expected", [
    (202, "message", 70, 60, "completed_after_acceptance"),
    (502, "message", 350, 300, "completed_after_transport_timeout"),
    (504, "change_set", 350, 300, "completed_after_transport_timeout"),
    ("ReadTimeout", "message", 295, 300, "completed_after_transport_timeout"),
    ("ReadTimeout", "message", 294, 300, "transport_timeout_latency_regression"),
    (502, "message", 350, 1, "transport_timeout_latency_regression"),
    ("ReadTimeout", "assistant_failure", 350, 300, "assistant_turn_provider_unavailable"),
    ("ReadTimeout", "assistant_turn", 350, 300, "assistant_turn_stopped"),
    ("ReadTimeout", "unsettled", 350, 300, "transport_timeout_unsettled"),
    (504, "too_late", 350, 300, "transport_timeout_unsettled"),
])
def test_turn_transport_recovery_polls_to_settlement(
    monkeypatch, tmp_path, transport, kind, planned_seconds, elapsed_seconds, expected,
):
    import asyncio
    import sys
    from types import SimpleNamespace
    import httpx
    from scripts import scale_workload

    clock, posts, recovery_polls = [0.0], [], []
    saved, lost_response = asyncio.Event(), False
    request_id = str(uuid4())
    pending_items = [
        {"kind": "message", "message": {"role": "candidate", "metadata": {"request_message_id": request_id}}},
        {"kind": "message", "message": {"role": "assistant", "metadata": {"request_message_id": "old"}}},
        *[{"kind": item_kind, "request_message_id": "old"} for item_kind in ("change_set", "assistant_failure")],
    ]

    async def respond(request):
        nonlocal lost_response
        route = request.url.path.rsplit("/", 1)[-1]
        if route == "turn":
            posts.append(json.loads(request.content))
            await saved.wait()
            lost_response = True
            clock[0] = elapsed_seconds
            if transport == "ReadTimeout":
                raise httpx.ReadTimeout("synthetic read timeout")
            return httpx.Response(transport, text="gateway timeout")
        if route == "messages":
            return httpx.Response(201, json={"message_id": request_id})
        if route == "conversation":
            if lost_response:
                recovery_polls.append(request.headers.get("If-None-Match"))
                asyncio.get_running_loop().call_soon(clock.__setitem__, 0, clock[0] + 2)
                if len(recovery_polls) < 3:
                    return httpx.Response(304)
                if kind in {"unsettled", "too_late"}:
                    asyncio.get_running_loop().call_soon(clock.__setitem__, 0, planned_seconds + 275.001)
                item = {"kind": kind, "request_message_id": request_id, "outcome": "stopped",
                        "error_code": "assistant_turn_provider_unavailable", "can_retry": False}
                if kind in {"message", "too_late"}:
                    item = {"kind": "message", "message": {
                        "role": "assistant", "metadata": {"request_message_id": request_id}}}
                return httpx.Response(200, json={"items": pending_items + [item], "active_turn": None},
                                      headers={"ETag": '"settled"'})
            return httpx.Response(200, json={"items": pending_items, "active_turn": {"request_message_id": request_id}},
                                  headers={"ETag": '"pending"'})
        if route == "artifact":
            return httpx.Response(200, json={"format": "text", "latest_revision": {
                "revision_id": "revision", "content_hash": "hash", "content": ""}})
        if route == "revisions":
            saved.set()
            return httpx.Response(201, json={})
        assert route in {"ready", "progress", "artifacts"}
        return httpx.Response(200, json={})

    monkeypatch.setattr(workspace_load, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(scale_workload, "model_delay", lambda rng: planned_seconds / 2)
    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **kwargs:
                        client(*args, transport=httpx.MockTransport(respond), **kwargs))
    report = asyncio.run(asyncio.wait_for(workspace_load.run_batch_load(
        "http://localhost", [{"session_id": str(uuid4()), "token": "synthetic", "artifact_id": "artifact",
                              "save_contents": ["a", "b"]}],
        active_seconds=.5, launch_seconds=0, active_poll_seconds=.001, idle_poll_seconds=.001, save_interval_seconds=.001,
    ), timeout=3))
    assert posts == [{"request_message_id": request_id}]
    assert recovery_polls == ['"pending"'] * 3
    assert report["conditional_polls"]["conversation"]["not_modified"] == 2
    turn, = report["turns"]
    assert turn["outcome"] == expected
    assert turn["transport_elapsed_ms"] == elapsed_seconds * 1000
    assert turn["settle_poll_late_ms"] == max(0, turn["settled_elapsed_ms"] - planned_seconds * 1000 - 5000)
    assert turn["planned_call_delays_ms"] == [planned_seconds * 500] * 2
    assert not turn["measurement_received"]
    if transport == 202:
        from scripts.scale_latency import apply_server_latencies
        from copy import deepcopy
        events = [json.dumps(dict(event="request_completed", request_id=key, latency_ms=1))
                  for key in report["request_routes"]]
        for delays, passed in [([], False), ([65000], False), ([30000, 30000], False), ([31000, 34000], True)]:
            result = deepcopy(report)
            calls = [json.dumps(dict(event="scale_model_call", seed=turn["seed"], delay_ms=ms)) for ms in delays]
            apply_server_latencies(result, events + calls)
            assert result["passed"] is passed, result["failures"]
            if len(delays) == 1:
                assert "assistant_turn: expected one tool call and one answer" in result["failures"]
            if delays == [30000, 30000]:
                assert "assistant_turn: p95 overhead exceeds 5000 ms" in result["failures"]
            if delays:
                assert result["model_calls_per_turn"] == {str(len(delays)): 1}
                assert result["assistant_overhead_ms"]["p95_ms"] == turn["settled_elapsed_ms"] - sum(delays)
                assert result["routes"]["assistant_turn"]["count"] == 1
        return
    success = expected == "completed_after_transport_timeout"
    assert report["passed"] is False
    assert "missing_measured_assistant_turn" in report["failures"]
    assert report["expected_outcomes"] == ({expected: 1} if success else {})
    assert report["lifecycle_failures"] == ({} if success else {expected: 1})
    assert report["errors_by_route"] == {}
    assert report["transport_errors_by_type"] == {}
    assert "assistant_turn" not in report["routes"]
    assert "assistant_turn" not in report["p95_budgets_ms"]
    assert report["assistant_overhead_ms"] is None
    assert report["model_delay_ms"] is None

    if transport == 502 and kind == "message" and success:
        async def completed_report(*args, **kwargs):
            return report
        monkeypatch.setattr(workspace_load, "run_batch_load", completed_report)
        manifest, output = tmp_path / "participants.json", tmp_path / "load.json"
        manifest.write_text(json.dumps([{"study_entry": {"participant_id": "test"}, "tenant_id": "synthetic"}]))
        monkeypatch.setattr(sys, "argv", ["workspace_load", "--base-url", "http://localhost", "--manifest", str(manifest),
                                        "--participants", "1", "--output", str(output)])
        assert workspace_load.main() == 1
        monkeypatch.setattr(sys, "argv", [*sys.argv, "--allow-pending"])
        assert workspace_load.main() == 1
        report.update(passed=None, failures=[])
        assert workspace_load.main() == 0
        report["passed"] = False
        report["failures"].append("incomplete")
        assert workspace_load.main() == 1
        assert json.loads(output.read_text())["expected_outcomes"] == {"completed_after_transport_timeout": 1}
        assert "| completed_after_transport_timeout | 1 |" in output.with_suffix(".md").read_text()


def test_batch_turns_choose_replicas_independently(workspace_server, monkeypatch):
    import asyncio
    import httpx
    from types import SimpleNamespace
    base, participants, _, _ = workspace_server
    original = httpx.AsyncClient.request
    origins, clock = [], [0.0]

    async def forward(client, method, url, **kwargs):
        parsed = urlsplit(url)
        if parsed.path.endswith("/assistant/turn"):
            origins.append(f"{parsed.scheme}://{parsed.netloc}")
        response = await original(client, method, base + parsed.path, **kwargs)
        if parsed.path.endswith("/assistant/turn"):
            clock[0] += 1
        return response

    monkeypatch.setattr(httpx.AsyncClient, "request", forward)
    monkeypatch.setattr(workspace_load, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    report = asyncio.run(workspace_load.run_batch_load(
        base, participants[:1], additional_base_urls=("http://localhost:1",), active_seconds=4,
        launch_seconds=0, turn_interval_seconds=.001, idle_poll_seconds=.001,
        active_poll_seconds=.001, save_interval_seconds=.001, seed=17,
    ))
    assert not report["errors_by_route"]
    assert set(origins) == {base, "http://localhost:1"}
