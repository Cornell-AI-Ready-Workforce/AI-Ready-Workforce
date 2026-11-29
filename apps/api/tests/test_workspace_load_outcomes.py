import json
import time
from types import SimpleNamespace

import pytest

from scripts import workspace_load
from scripts.scale_latency import apply_server_latencies
from test_workspace_load import workspace_server as workspace_server


@pytest.fixture
def run_one_batch(monkeypatch):
    import asyncio
    import httpx

    client_class = httpx.AsyncClient

    async def run(base, participants, *, active_seconds=.05, launch_seconds=0, **options):
        request = client_class.request
        clock, completed = [0.0], set()
        finished = asyncio.Event()

        async def track(client, method, url, **kwargs):
            try:
                response = await request(client, method, url, **kwargs)
            except httpx.HTTPError as error:
                response = error
            route = next((path for path in ("/assistant/turn", "/revisions") if url.endswith(path)), None)
            if route is not None:
                completed.add(url)
                if len(completed) == 2 * len(participants):
                    clock[0] = active_seconds + 1
                    finished.set()
                # Keep either loop from starting another operation before its peer finishes.
                await finished.wait()
            if isinstance(response, httpx.HTTPError):
                raise response
            return response

        with monkeypatch.context() as batch:
            batch.setattr(client_class, "request", track)
            batch.setattr(workspace_load, "time", SimpleNamespace(monotonic=lambda: clock[0]))
            return await asyncio.wait_for(workspace_load.run_batch_load(
                base, participants, active_seconds=active_seconds, launch_seconds=launch_seconds, **options,
            ), timeout=30)

    return run


@pytest.mark.parametrize("delay, provider_failure", [(1, False), (46, False), (91, True)])
def test_synthetic_deadline_outcome_matches_real_app(
    client, candidate_headers, workspace_server, monkeypatch, run_one_batch, delay, provider_failure,
):
    import asyncio
    import httpx
    from fastapi.testclient import TestClient
    from app.api.v1.endpoints import candidate_workspace as endpoint
    from app.core.config import get_settings
    from app.providers import registry
    from app.services import candidate_workspace_assistant_turn as turn_service
    from app.repositories.runtime import session_repository
    from scripts import scale_workload
    from scripts.seed_qa_session import SYNTHETIC_QA_BODY
    from test_assistant_persona_v3 import _v3_session
    from workspace_turn_helpers import _post_message
    from app.services.candidate_workspace_turn import lifecycle

    session = _v3_session()
    message_id = _post_message(client, candidate_headers, str(session.id), SYNTHETIC_QA_BODY)
    settings = get_settings()
    monkeypatch.setattr(settings, "model_provider", "smoke")
    monkeypatch.setattr(settings, "assistant_turn_request_timeout_seconds", 1)
    monkeypatch.setattr(settings, "session_executor_timeout_seconds", 1)
    assert lifecycle._assistant_turn_stale_after().total_seconds() == 90
    # Synthetic sleeps advance the turn clock; completed work advances the batch clock.
    clock = [0.0]
    monkeypatch.setattr(endpoint, "monotonic", lambda: clock[0])
    monkeypatch.setattr(turn_service, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(scale_workload, "model_delay", lambda _rng: delay)
    monkeypatch.setattr(scale_workload, "configure", lambda _url: None)
    monkeypatch.setattr(registry, "SmokeProvider", registry.SmokeProvider)
    if provider_failure:
        def fail(*args, **kwargs):
            raise TimeoutError("synthetic provider failure")
        monkeypatch.setattr(registry.SmokeProvider, "workspace_turn", fail)
    registry.invalidate_tenant_provider_cache("tenant_a")
    responses = []
    request = httpx.AsyncClient.request
    try:
        with TestClient(scale_workload.create_api()) as api:
            async def forward_turn(client, method, url, **kwargs):
                if url.endswith("/assistant/turn"):
                    response = api.post(f"/v1/sessions/{session.id}/workspace/assistant/turn",
                                        headers=candidate_headers, json={"request_message_id": message_id})
                    responses.append(response)
                    return response
                return await request(client, method, url, **kwargs)

            monkeypatch.setattr(httpx.AsyncClient, "request", forward_turn)
            base, participants, _, _ = workspace_server
            report = asyncio.run(run_one_batch(base, participants[:1]))
    finally:
        registry.invalidate_tenant_provider_cache("tenant_a")

    response, = responses
    turn, = report["turns"]
    assert turn["synthetic_delay_ms"] == 2 * delay * 1000
    assert turn["turn_deadline_ms"] == 90_000
    assert turn["model_calls"] == 2
    events = session_repository.list_events(session.id)
    failed = [event for event in events if event["event_type"] == "assistant_turn_failed"]
    if provider_failure:
        assert response.status_code == 503, response.text
        assert response.json()["error_code"] == "assistant_turn_provider_unavailable"
        assert [event["payload"]["error_code"] for event in failed] == ["assistant_turn_provider_unavailable"]
        assert not report["passed"]
        assert report["expected_outcomes"] == {}
        assert report["errors_by_route"] == {"assistant_turn": {"503:assistant_turn_provider_unavailable": 1}}
    else:
        assert response.status_code == 201, response.text
        assert response.json()["kind"] == "assistant_message"
        assert "error_code" not in response.json()
        assert not failed
        assert sum(event["event_type"] == "assistant_turn_completed" for event in events) == 1
        # This checks deadline outcomes; shared-host latency belongs to the load gate.
        latency_failures = {f"{route}: p95 exceeds {budget} ms"
                            for route, budget in report["p95_budgets_ms"].items()}
        latency_failures.add(f"assistant_turn: p95 overhead exceeds {report['assistant_overhead_budget_ms']} ms")
        assert report["p95_budgets_ms"].keys() <= report["routes"].keys(), report
        assert set(report["failures"]) <= latency_failures, report
        assert report["expected_outcomes"] == ({"turn_deadline_synthetic_delay": 1} if 2 * delay > 90 else {})
        assert turn["outcome"] == ("turn_deadline_synthetic_delay" if 2 * delay > 90 else "completed")


@pytest.mark.parametrize("server_ms,missing", [(32, False), (501, False), (32, True)])
def test_batch_ordinary_latency_uses_complete_correlated_server_events(workspace_server, run_one_batch, server_ms, missing):
    import asyncio
    base, participants, _, state = workspace_server
    report = asyncio.run(run_one_batch(base, participants[:1]))
    assert report["passed"] is None
    assert not report["server_latency_checked"]
    assert set(report["request_routes"]) <= state["request_ids"]
    report["routes"]["progress"]["p95_ms"] = 784
    events = [json.dumps({"event": "request_completed", "request_id": key, "latency_ms": server_ms,
                         "path": "/private-path", "status_code": 304})
              for key, route in report["request_routes"].items()
              if not (missing and route == "progress")]
    events += [json.dumps({"event": "request_completed", "request_id": "profile", "latency_ms": 9000})]
    apply_server_latencies(report, ["not JSON", *("api | INFO " + event for event in events)])
    assert report["server_latency_checked"]
    assert report["passed"] is (server_ms < 500 and not missing)
    if missing:
        assert "progress: missing server latency measurements" in report["failures"]
    else:
        assert report["server_routes"]["progress"]["p95_ms"] == server_ms
        assert report["server_routes"]["progress"]["count"] == report["routes"]["progress"]["count"]
    assert "private-path" not in json.dumps(report)


def test_batch_load_keeps_polling_during_slow_turn_and_reports_error_codes(workspace_server, run_one_batch):
    import asyncio
    error_code = "database_statement_timeout"
    base, participants, seen, state = workspace_server
    state.update(turn_poll_target=4, poll_error=error_code)
    report = asyncio.run(run_one_batch(
        base, participants, active_seconds=.3, launch_seconds=.02,
        idle_poll_seconds=.04, active_poll_seconds=.02, turn_interval_seconds=.2, save_interval_seconds=.1,
    ))
    assert report["passed"] is False
    assert report["errors_by_status_code"] == {f"503:{error_code}": report["routes"]["progress"]["count"]}
    assert report["routes"]["assistant_turn"]["count"] >= 3
    assert all(state["turns_polled"][p["token"]] >= 1 for p in participants)
    assert report["routes"]["conversation"]["count"] > 9
    assert report["routes"]["artifact_save"]["count"] >= 3
    assert report["requests_per_second"] > 0
    exported = json.dumps(report)
    assert "private" not in exported
    assert not any(p["session_id"] in exported for p in participants)


def test_batch_assistant_budget_subtracts_fake_model_time(workspace_server, run_one_batch):
    import asyncio
    base, participants, _, state = workspace_server
    state["turn_delay"] = .1
    report = asyncio.run(run_one_batch(
        base, participants, active_seconds=.15, launch_seconds=0, turn_overhead_ms=.001,
    ))
    assert report["assistant_overhead_ms"]["p95_ms"] < report["routes"]["assistant_turn"]["p95_ms"]
    assert "assistant_turn: p95 overhead exceeds 0.001 ms" in report["failures"]


@pytest.mark.parametrize("delay, status, code", [
    (301, 409, "assistant_turn_deadline_exceeded"),
    (301, 503, "assistant_turn_provider_unavailable"),
])
def test_synthetic_delay_does_not_excuse_http_errors(workspace_server, run_one_batch, delay, status, code):
    import asyncio
    base, participants, _, state = workspace_server
    state.update(recorded_delay=delay, turn_status=status, turn_error=code)
    report = asyncio.run(run_one_batch(base, participants[:1], active_seconds=.05, launch_seconds=0))
    assert not report["passed"], report
    assert report["turns"][0]["synthetic_delay_ms"] == delay * 1000
    assert report["expected_outcomes"] == {}
    assert report["errors_by_route"] == {"assistant_turn": {f"{status}:{code}": 1}}


def test_batch_seed_and_alb_keepalive_are_recorded(workspace_server, run_one_batch, monkeypatch):
    import asyncio
    import httpx
    base, participants, _, _ = workspace_server
    client = httpx.AsyncClient
    limits = []

    def capture_client(*args, **kwargs):
        limits.append(kwargs["limits"].keepalive_expiry)
        return client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", capture_client)
    reports = [asyncio.run(run_one_batch(
        base, participants[:1], active_seconds=.05, launch_seconds=0, seed=17,
    )) for _ in range(2)]
    assert limits == [300] * 4
    assert all(report["seed"] == 17 for report in reports)
    assert reports[0]["turns"][0]["seed"] == reports[1]["turns"][0]["seed"]
    assert reports[0]["turns"][0]["planned_call_delays_ms"] == reports[1]["turns"][0]["planned_call_delays_ms"]


@pytest.mark.parametrize("route, error", [
    ("assistant/turn", "ConnectTimeout"), ("progress", "ReadTimeout"),
])
def test_other_transport_errors_still_fail(workspace_server, run_one_batch, monkeypatch, route, error):
    import asyncio
    import httpx
    base, participants, _, _ = workspace_server
    request = httpx.AsyncClient.request

    async def timeout(client, method, url, **kwargs):
        if url.endswith("/" + route):
            raise getattr(httpx, error)("transport failure")
        return await request(client, method, url, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "request", timeout)
    # Progress polling starts unconditionally and can repeat while a turn is in flight.
    if route == "progress":
        report = asyncio.run(workspace_load.run_batch_load(base, participants[:1], active_seconds=.05, launch_seconds=0))
    else:
        report = asyncio.run(run_one_batch(base, participants[:1]))
    assert not report["passed"]
    assert report["expected_outcomes"] == {}
    metric = route.replace("/", "_")
    count = report["routes"][metric]["count"] if route == "progress" else 1
    assert count >= 1
    assert report["errors_by_route"] == {metric: {f"transport:{error}": count}}


@pytest.mark.parametrize("item, settles", [
    ({"kind": "assistant_turn", "outcome": "stopped", "request_message_id": "this"}, True),
    ({"kind": "assistant_turn", "outcome": "stopped", "request_message_id": "old"}, False),
    ({"kind": "assistant_turn", "outcome": "failed", "request_message_id": "this"}, False),
    ({"kind": "assistant_turn", "outcome": "completed", "request_message_id": "this"}, False),
    ({"kind": "unknown", "outcome": "stopped", "request_message_id": "this"}, False),
    ({"kind": "assistant_failure", "request_message_id": "this"}, True),
    ({"kind": "change_set", "request_message_id": "this"}, True),
    ({"kind": "message", "message": {"role": "assistant", "metadata": {"request_message_id": "this"}}}, True),
    ({"kind": "message", "message": {"role": "candidate", "metadata": {"request_message_id": "this"}}}, False),
])
def test_only_a_reply_change_set_failure_or_stop_settles_a_turn(item, settles):
    assert workspace_load._settles_turn(item, "this") is settles
