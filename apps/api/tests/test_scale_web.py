"""The batch gate exercises the built candidate proxy and records local capacity."""

import asyncio
import hashlib
import hmac
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest


def test_working_times_replay_and_spread_over_twenty_minutes():
    from scripts.scale_workload import working_times
    times = working_times(25, 300, 406)
    assert times == working_times(25, 300, 406)
    assert times != working_times(25, 300, 407)
    assert min(times) == 300 and max(times) == 1500
    assert len(set(times)) == 25
    assert working_times(1, 300, 406) == [300]


def test_study_entry_limit_from_one_address(client, monkeypatch):
    from app.api.v1.endpoints import assessment_runs
    from app.core.config import get_settings
    from app.core import rate_limit
    from scripts import scale_workload

    with monkeypatch.context() as env:
        env.setattr(scale_workload.os, "environ", os.environ.copy())
        scale_workload.configure("postgresql+psycopg://aiw_scale_runtime:x@postgres:5432/aiw_scale_gate")
        limit = int(os.environ["AIW_ASSESSMENT_PUBLIC_RATE_LIMIT"])
    api = Path(__file__).resolve().parents[3] / "deploy/aws/ecs/task-definitions/api.json"
    settings = json.loads(api.read_text())["containerDefinitions"][0]["environment"]
    assert limit == int(next(row["value"] for row in settings if row["name"] == "AIW_ASSESSMENT_PUBLIC_RATE_LIMIT")) == 600
    monkeypatch.setattr(get_settings(), "assessment_public_rate_limit", limit)
    monkeypatch.setattr(get_settings(), "trusted_proxy_hops", 1)
    clock = [0]
    monkeypatch.setattr(rate_limit, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(assessment_runs, "enter_study_participant",
                        lambda **kwargs: (SimpleNamespace(start_url="https://example.test/start"), True))

    def enter():
        return client.post("/v1/assessment-study-entry", headers={"X-Forwarded-For": "192.0.2.1"},
                           json=scale_workload.arrival("scale-0")["study_entry"])

    for _ in range(600):
        assert enter().status_code == 201
    clock[0] = 59
    refused = enter()
    assert refused.status_code == 429 and refused.headers["Retry-After"] == "60"
    clock[0] = 60
    assert enter().status_code == 201


@pytest.mark.parametrize("progress_ms,server_ms,side", [(10, 5, None), (1200, 5, "client"), (10, 700, "server")])
def test_batch_sends_conditional_polls_and_turns_to_candidate_proxy(monkeypatch, progress_ms, server_ms, side):
    from scripts import workspace_load
    from scripts.scale_latency import apply_server_latencies
    key = "ab" * 32
    monkeypatch.setenv("AIW_SESSION_BINDING_SECRET", key)
    seen = []
    clock = [0.0]

    def respond(request):
        path = request.url.path
        if path == "/v1/meta/ready":
            assert request.url.port == 8001
            return httpx.Response(200, json={})
        if path == "/v1/assessment-launch":
            assert request.url.port == 8001
            return httpx.Response(201, json={"session_id": "s", "access_token": "synthetic"})
        if path == "/v1/sessions/s/events":
            assert request.url.port == 8001
            return httpx.Response(202, json={})
        assert request.url.port == 3001 and path.startswith("/api/candidate/s/workspace/")
        assert "authorization" not in request.headers
        cookies = request.headers["cookie"]
        assert "aiw-session.s=synthetic" in cookies and "aiw-session-id.s=s" in cookies
        assert "aiw-session-sig.s=" + hmac.new(key.encode(), b"s", hashlib.sha256).hexdigest() in cookies
        if request.method != "GET":
            assert "aiw-csrf.s=" + request.headers["X-CSRF-Token"] in cookies
        name = path.split("/")[-1]
        seen.append(name)
        headers = {"x-request-id": f"proxy-{len(seen)}", "etag": '"v1"'}
        if name == "progress":
            if seen.count(name) == 1:
                clock[0] += progress_ms / 1000
                return httpx.Response(200, headers=headers, json={"deliverables": [
                    {"key": "draft", "eligible_artifact_ids": ["a"]}]})
            assert request.headers["If-None-Match"] == '"v1"'
            return httpx.Response(304, headers=headers)
        if name == "messages":
            return httpx.Response(201, json={"message_id": "m"}, headers=headers)
        if name == "turn":
            assert int(request.url.params["scale_seed"]) > 0
            clock[0] += 1
            return httpx.Response(201, headers=headers, json={"kind": "assistant_message", "_scale": {
                "X-Scale-Model-Delay-Ms": "0", "X-Scale-Model-Calls": "2", "X-Scale-Turn-Deadline-Ms": "60000"}})
        if name == "a":
            return httpx.Response(200, headers=headers, json={"format": "text", "latest_revision": {
                "content": "sample", "revision_id": "r", "content_hash": "h"}})
        return httpx.Response(201 if name == "revisions" else 200, headers=headers, json={"items": []})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs))
    monkeypatch.setattr(workspace_load, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    report = asyncio.run(asyncio.wait_for(workspace_load.run_batch_load(
        "http://127.0.0.1:8001", [{"launch_token": "synthetic-launch", "artifact_id": "a"}],
        app_base_urls=("http://127.0.0.1:3001",), active_seconds=.01, launch_seconds=0), timeout=3))
    assert {"conversation", "progress", "artifacts", "turn"} <= set(seen)
    assert report["conditional_polls"]["progress"]["not_modified"] == 1
    assert report["app_requests_by_route"]["assistant_turn"] == 1
    assert report["model_calls_per_turn"] == {"2": 1}
    assert all(key.startswith("proxy-") for key, route in report["request_routes"].items()
               if route not in {"ready", "launch", "preflight"})
    events = [json.dumps({"event": "request_completed", "request_id": key,
                          "latency_ms": server_ms if route == "progress" else 5})
              for key, route in report["request_routes"].items()]
    apply_server_latencies(report, events)
    assert report["routes"]["progress"]["p95_ms"] == pytest.approx(progress_ms)
    assert report["server_routes"]["progress"]["p95_ms"] == server_ms
    assert report["failures"] == ([f"progress: {side} p95 exceeds 500 ms"] if side else [])
    assert report["passed"] is (side is None)
    assert report["driver_started_at"] <= report["driver_finished_at"]
    assert report["app_requests_by_route"].keys() <= report["p95_budgets_ms"].keys()


def test_gate_reports_quota_normalized_cpu_and_pool_acquisition():
    from scripts.scale_gate import add_capacity_report
    samples = [{"Name": "web1", "CPUPerc": "20%"}, {"Name": "web2", "CPUPerc": "45%"},
               {"Name": "api1", "CPUPerc": "75%"}]
    services = {"web1": "app", "web2": "app", "api1": "api"}
    report = {"passed": True, "failures": [], "driver_started_at": 10, "driver_finished_at": 20}
    lines = ['api | {"event": "scale_pool_acquire", "service": "api", "wait_ms": 4.5, "timestamp": 15}',
             'worker | {"event": "scale_pool_acquire", "service": "worker", "wait_ms": 1.0, "timestamp": 12}',
             'api | {"event": "scale_pool_acquire", "service": "api", "wait_ms": 80, "timestamp": 9}',
             'api | {"event": "scale_pool_acquire", "service": "api", "wait_ms": 90, "timestamp": 21}']
    add_capacity_report(report, samples, services, lines)
    assert report["app_cpu_percent"]["p95"] == 90 and report["app_cpu_percent"]["count"] == 2
    waits = report["db_pool_wait_ms"]
    assert waits["api"]["p95_ms"] == 4.5 and waits["api"]["count"] == 1
    assert waits["worker"]["p95_ms"] == 1.0 and waits["worker"]["count"] == 1
    assert report["passed"]
    add_capacity_report(report, samples[:1], services, [])
    assert not report["passed"]
    assert set(report["failures"]) == {"missing_app_cpu", "missing_api_db_pool_wait", "missing_worker_db_pool_wait"}


@pytest.mark.parametrize("startup", [False, True])
def test_worker_samples_cannot_satisfy_api_pool_check(startup):
    from scripts.scale_gate import add_capacity_report
    report = {"failures": [], "driver_started_at": 100, "driver_finished_at": 120}
    lines = ['worker | {"event": "scale_pool_acquire", "service": "worker", "wait_ms": 2, "timestamp": 110}']
    if startup:
        lines.append('api | {"event": "scale_pool_acquire", "service": "api", "wait_ms": 10, "timestamp": 90}')
    add_capacity_report(report, [{"Name": "web", "CPUPerc": "1%"}], {"web": "app"}, lines)
    assert report["failures"] == ["missing_api_db_pool_wait"]
    assert not report["passed"]


def test_request_counts_by_api_container_include_idle_replicas():
    from scripts.scale_gate import add_capacity_report
    services = {f"aiw-scale-42-api-{n}": "api" for n in range(1, 4)}
    report = {"failures": [], "driver_started_at": 100, "driver_finished_at": 120}
    lines = [name + '  | {"event": "request_completed"}' for name in ("api-1", "api-1", "api-2", "app-1")]
    lines.append('api-2  | {"event": "other"}')
    add_capacity_report(report, [], services, lines)
    assert report["api_requests_by_container"] == {
        "aiw-scale-42-api-1": 2, "aiw-scale-42-api-2": 1, "aiw-scale-42-api-3": 0,
    }


def test_local_pool_timing_records_a_real_checkout(monkeypatch, caplog):
    from app.core import telemetry
    from app.db.session import engine
    from scripts.scale_workload import install_pool_timing

    monkeypatch.setattr(telemetry, "database_operation", telemetry.database_operation)
    install_pool_timing("api")
    with caplog.at_level("INFO", logger="aiw.scale"), engine.connect():
        pass
    event, = [json.loads(record.message) for record in caplog.records if record.name == "aiw.scale"]
    assert event["event"] == "scale_pool_acquire" and event["wait_ms"] >= 0
    assert event["outcome"] == "ok" and event["service"] == "api"
    assert event["timestamp"] > 0


@pytest.mark.parametrize("detail, code", [
    ("Assessment feedback is not ready yet.", "feedback_pending"),
    ("other", "conflict"),
])
def test_rig_keeps_turn_measurements_and_only_marks_known_pending_feedback(monkeypatch, detail, code):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from fastapi.responses import JSONResponse
    from app import main
    from scripts import scale_workload

    api = FastAPI()

    @api.post("/turn", status_code=201)
    def run_turn():
        import random
        assert scale_workload.TURN_SEED.get() == 42
        assert scale_workload.MODEL_RNG.get().random() == random.Random(42).random()
        scale_workload.MODEL_DELAYS.get().extend([2.0, 3.0])
        return {"kind": "assistant_message"}

    @api.get("/debrief")
    def debrief():
        return JSONResponse({"detail": detail, "error_code": "conflict"}, status_code=409)

    monkeypatch.setattr(main, "app", api)
    monkeypatch.setattr(scale_workload, "configure", lambda url: None)
    monkeypatch.setattr(scale_workload, "install_provider", lambda *args, **kwargs: None)
    with TestClient(scale_workload.create_api()) as client:
        response = client.post("/turn?scale_seed=42")
        assert response.status_code == 201
        timing = response.json()["_scale"]
        assert timing["X-Scale-Model-Calls"] == "2" and float(timing["X-Scale-Model-Delay-Ms"]) == 5000
        assert client.get("/debrief").json()["error_code"] == code


@pytest.mark.parametrize("target", [
    "aiw_scale_runtime:x@remote.example.test:5432/aiw_scale_gate",
    "aiw_scale_runtime:x@postgres:5432/aiw_demo",
    "aiw:x@postgres:5432/aiw_scale_gate",
    "aiw_scale_runtime:x@postgres:5432/aiw_scale_gate?host=remote.example.test",
    "aiw_scale_runtime:x@localhost:5433/aiw_scale_gate",
])
def test_scale_runtime_refuses_other_databases(monkeypatch, target):
    from scripts import scale_workload
    monkeypatch.setattr(os, "environ", os.environ.copy())
    with pytest.raises(ValueError, match="Compose"):
        scale_workload.configure("postgresql+psycopg://" + target)


@pytest.mark.parametrize("workers", [1, 2])
def test_load_requires_three_workers_for_200_people(tmp_path, monkeypatch, capsys, workers):
    from scripts import scale_gate

    def unexpected(*args, **kwargs):
        pytest.fail("started work before checking worker capacity")

    monkeypatch.setattr(scale_gate, "run", unexpected)
    monkeypatch.setattr(scale_gate, "load_identity", unexpected)
    monkeypatch.setattr(sys, "argv", ["scale_gate", "load", "--participants", "200",
                        "--worker-containers", str(workers), "--family-manifest", "unused.yaml",
                        "--output", str(tmp_path)])
    with pytest.raises(SystemExit) as error:
        scale_gate.main()
    assert error.value.code == 2
    assert "--worker-containers" in capsys.readouterr().err


@pytest.mark.parametrize("key", ["PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE"])
def test_plan_gate_rejects_inherited_database_overrides(monkeypatch, tmp_path, key):
    from scripts.scale_plans import run_gate
    monkeypatch.setenv(key, "remote")
    with pytest.raises(ValueError, match=key):
        run_gate("postgresql+psycopg://127.0.0.1:56433/aiw_scale_gate", tmp_path / "manifest", tmp_path)
