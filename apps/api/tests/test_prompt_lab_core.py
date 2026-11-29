import json
import multiprocessing
from pathlib import Path
from types import SimpleNamespace
import sys

from threading import BoundedSemaphore

import pytest
from prompt_lab_fixtures import export as export

from scripts.prompt_lab.errors import LabError
from scripts.prompt_lab.guard import RateLimitGuard
from scripts.prompt_lab.providers import ProviderFactory, Recorder
from scripts.prompt_lab.storage import freeze_cached, freeze_path, write_json
from scripts.prompt_lab.trees import check_environment, verify_app_tree


@pytest.fixture(autouse=True)
def harness_scripts(monkeypatch):
    import scripts
    from scripts.prompt_lab.trees import HARNESS_SCRIPTS

    monkeypatch.setattr(scripts, "__path__", [str(HARNESS_SCRIPTS)])


@pytest.mark.parametrize("failure", ["fsync", "replace"])
def test_private_write_failure_preserves_old_file(tmp_path, monkeypatch, failure):
    import os
    from scripts.prompt_lab.storage import write_text

    path = tmp_path / "result.json"
    write_json(path, {"old": True})

    def fail(*args):
        assert path.read_text() == '{\n  "old": true\n}\n'
        raise OSError("fixture")

    monkeypatch.setattr(os, failure, fail)
    with pytest.raises(OSError):
        write_text(path, "replacement")
    assert json.loads(path.read_text()) == {"old": True}
    assert list(tmp_path.iterdir()) == [path]


def test_scripts_modules_must_come_from_harness(tmp_path, monkeypatch):
    harness = Path(__file__).resolve().parents[3]
    monkeypatch.setitem(
        sys.modules, "scripts.rescore_export", SimpleNamespace(__file__=str(tmp_path / "rescore_export.py"))
    )
    with pytest.raises(LabError, match="wrong_scripts_tree"):
        verify_app_tree(harness)


def test_freeze_cache_identity_reuse_and_private_modes(tmp_path):
    root = tmp_path / "private" / "frozen"
    path = freeze_path(root, "synthetic", "a" * 40, "b" * 64)
    assert path.name == "synthetic-aaaaaaaaaaaa-bbbbbbbbbbbb.json"
    calls = []

    def freeze():
        calls.append(1)
        return {"text": "synthetic@example.invalid"}

    assert freeze_cached(path, {"input": "one"}, freeze) == {"text": "synthetic@example.invalid"}
    assert freeze_cached(path, {"input": "one"}, freeze) == {"text": "synthetic@example.invalid"}
    assert calls == [1]
    with pytest.raises(LabError, match="freeze_cache_mismatch"):
        freeze_cached(path, {"input": "two"}, freeze)
    assert freeze_path(root, "synthetic", "a" * 40, "c" * 64) != path
    for directory in (root, root.parent):
        assert directory.stat().st_mode & 0o777 == 0o700
    assert path.stat().st_mode & 0o777 == 0o600
    path.chmod(0o644)
    write_json(path, {"preserved": True})
    assert path.stat().st_mode & 0o777 == 0o600


def test_wrong_tree_and_dependency_environment_checks(tmp_path, monkeypatch):
    harness = Path(__file__).resolve().parents[3]
    verify_app_tree(harness)
    monkeypatch.setitem(sys.modules, "app.foreign", SimpleNamespace(__file__=str(tmp_path / "foreign.py")))
    with pytest.raises(LabError, match="wrong_api_tree"):
        verify_app_tree(harness)
    left, right = tmp_path / "left", tmp_path / "right"
    left.mkdir()
    right.mkdir()
    (left / "uv.lock").write_text("first")
    (right / "uv.lock").write_text("second")
    with pytest.raises(LabError, match="dependency_env_mismatch") as error:
        check_environment(left, right)
    assert len(error.value.detail["harness"]) == len(error.value.detail["arm"]) == 64
    assert error.value.detail["harness"] != error.value.detail["arm"]


def test_rate_limit_window_latches_and_is_shared_with_spawned_worker():
    mp = multiprocessing.get_context("spawn")
    guard = RateLimitGuard(mp)
    for stamp in (0, 1, 2, 3, 121):
        guard.rate_limited(stamp)
    assert not guard.stopped.is_set()
    process = mp.Process(target=_hit_guard, args=(guard,))
    process.start()
    process.join(timeout=15)
    assert process.exitcode == 0
    assert guard.stopped.is_set()
    guard.rate_limited(500)
    assert guard.stopped.is_set()


def _hit_guard(guard):
    guard.rate_limited(121)


def test_provider_records_repairs_attempts_and_rejects_wrong_served_model():
    from app.providers.contracts import ProviderOutput
    from app.providers.llm_call_context import LLMCallContext

    runtime = {
        "agents": {
            "assistant": dict(
                model="expected",
                route="expected",
                reasoning_effort="low",
                request_timeout_seconds=240,
                max_retries=2,
                max_output_tokens=None,
            )
        }
    }
    guard = RateLimitGuard(multiprocessing.get_context("spawn"))
    factory = ProviderFactory(runtime, "assistant", semaphore=BoundedSemaphore(8), guard=guard)
    output = ProviderOutput(
        content="{}", model="expected", provider="stub", model_served="different", latency_ms=4, attempts=3
    )
    provider = Recorder(SimpleNamespace(evaluate_structured=lambda *a, **k: output), factory, "assistant")
    with pytest.raises(LabError, match="served_model_mismatch"):
        provider.evaluate_structured(
            "\n# Repair evidence\n{}", context=LLMCallContext(tenant_id="test", purpose="candidate_workspace_assistant_turn")
        )
    assert guard.model_mismatch.is_set()
    assert factory.calls[0]["attempts"] == 3
    assert factory.calls[0]["repaired"] is True
    assert factory.calls[0]["model_served"] == "different"
    assert "content" not in factory.calls[0]
    json.dumps(factory.calls)


@pytest.mark.parametrize("reason", ["rate_limit_guard_stopped", "served_model_mismatch"])
def test_guard_finishes_inflight_items_and_records_every_queued_item(tmp_path, monkeypatch, reason):
    from threading import Barrier
    from scripts.prompt_lab import worker
    from scripts.prompt_lab.adapters.base import Output
    from scripts.prompt_lab.cases import Case, input_hash

    source = tmp_path / "input.json"
    source.write_text("{}")
    cases = [
        Case(
            id=f"case-{index}",
            agent="assistant",
            origin="hand_written",
            input=dict(export=str(source), pid="P01", task=1, turn=1),
        )
        for index in range(6)
    ]
    path = tmp_path / "frozen.json"
    write_json(path, {"frozen": {"value": {}}})
    freezes = {case.id: dict(status="ok", input_sha256=input_hash(case), path=str(path)) for case in cases}
    guard = RateLimitGuard(multiprocessing.get_context("spawn"))
    barrier = Barrier(2)

    def run(case, frozen, ctx):
        barrier.wait(timeout=5)
        if reason == "served_model_mismatch":
            guard.model_mismatch.set()
        else:
            for _ in range(5):
                guard.rate_limited()
        return Output(output={"finished": True})

    monkeypatch.setattr(worker, "get_adapter", lambda _: SimpleNamespace(run=run))
    config = dict(
        arm="production",
        arm_sha="a" * 40,
        harness_sha="b" * 40,
        tree=str(Path(__file__).resolve().parents[3]),
        runtime={},
        out=str(tmp_path / "run"),
        repeats=1,
        workers=2,
        dry_run=True,
    )
    rows = worker.run_batch(cases, freezes, config, guard)
    assert len(rows) == 6
    assert sum(row["output"].get("finished", False) for row in rows) == 2
    stopped = [row for row in rows if row["failure_code"] == "guard_stopped"]
    assert len(stopped) == 4
    assert {row["output"]["guard_reason"] for row in stopped} == {reason}
    assert len(list((tmp_path / "run/results").rglob("*.json"))) == 6


def test_transport_retry_errors_count_even_when_call_succeeds(monkeypatch):
    from app.providers.contracts import ProviderOutput
    from app.providers.litellm_provider import LiteLLMProvider
    from app.providers.llm_call_context import LLMCallContext
    from scripts.prompt_lab.providers import install_transport_guard

    runtime = {
        "agents": {
            "assistant": dict(
                model="expected",
                route="expected",
                reasoning_effort="low",
                request_timeout_seconds=240,
                max_retries=2,
                max_output_tokens=None,
            )
        }
    }
    guard = RateLimitGuard(multiprocessing.get_context("spawn"))
    factory = ProviderFactory(runtime, "assistant", semaphore=BoundedSemaphore(8), guard=guard)
    monkeypatch.setattr(LiteLLMProvider, "_emit_call_log", LiteLLMProvider._emit_call_log)
    install_transport_guard(guard)

    def invoke(*args, **kwargs):
        for attempt in range(1, 6):
            LiteLLMProvider._emit_call_log(event="llm_call_retry", error_code=429, attempt=attempt)
        return ProviderOutput(
            content="{}", model="expected", provider="stub", model_served="expected", latency_ms=1, attempts=6
        )

    provider = Recorder(SimpleNamespace(evaluate_structured=invoke, transport_guarded=True), factory, "assistant")
    provider.evaluate_structured(
        "synthetic", context=LLMCallContext(tenant_id="test", purpose="candidate_workspace_assistant_turn")
    )
    assert guard.count.value == 5
    assert guard.stopped.is_set()
    assert factory.calls[0]["attempts"] == 6


@pytest.mark.parametrize("status_code", [None, 429])
def test_live_guard_counts_gateway_body_codes_once(tmp_path, monkeypatch, status_code):
    from app.providers import litellm_provider
    from app.providers.llm_call_context import LLMCallContext
    from scripts.prompt_lab.providers import install_transport_guard
    from prompt_lab_fixtures import fixture_runtime

    runtime = fixture_runtime(tmp_path)
    guard = RateLimitGuard(multiprocessing.get_context("spawn"))
    factory = ProviderFactory(runtime, "assistant", semaphore=BoundedSemaphore(8), guard=guard)
    monkeypatch.setattr(
        litellm_provider.LiteLLMProvider, "_emit_call_log", litellm_provider.LiteLLMProvider._emit_call_log
    )
    install_transport_guard(guard)
    failure = RuntimeError("RESOURCE_EXHAUSTED")
    failure.status_code = status_code

    def completion(**kwargs):
        raise failure

    monkeypatch.setattr(litellm_provider, "_default_completion_fn", completion)
    provider = factory()
    for _ in range(5):
        with pytest.raises(RuntimeError, match="RESOURCE_EXHAUSTED"):
            provider.evaluate_structured(
                "",
                response_schema={"type": "object"},
                context=LLMCallContext(tenant_id="test", purpose="candidate_workspace_assistant_turn"),
            )
    assert guard.count.value == 5
    assert guard.stopped.is_set()
    assert all(row["model_served"] == "" and row["failure_code"] for row in factory.calls)


def test_pack_override_preserves_production_snapshot_and_accepts_private_pack(tmp_path):
    from scripts.prompt_lab.adapters.base import ArmContext
    from scripts.prompt_lab.cases import Case
    from scripts.prompt_lab.packets import pack_path

    tree = tmp_path / "tree"
    pack = tree / "pack"
    pack.mkdir(parents=True)
    case = Case(
        id="pack",
        agent="assistant",
        origin="hand_written",
        pack="pack",
        input=dict(export="missing", pid="P01", task=1, turn=1),
    )
    ctx = ArmContext("production", tree, {}, lambda kind: None, tmp_path / "frozen")
    assert pack_path(case, ctx) is None
    ctx.arm = "proposed"
    assert pack_path(case, ctx) == pack
    case.pack = "../outside"
    with pytest.raises(LabError, match="pack_absolute_path_required"):
        pack_path(case, ctx)
    outside = tmp_path / "outside"
    outside.mkdir()
    with pytest.raises(LabError, match="pack_absolute_path_required"):
        pack_path(case, ctx)
    (tree / "link").symlink_to(outside, target_is_directory=True)
    case.pack = "link"
    with pytest.raises(LabError, match="pack_absolute_path_required"):
        pack_path(case, ctx)
    case.pack = str(outside)
    assert pack_path(case, ctx) == outside


@pytest.mark.parametrize(
    "error,expected",
    [
        (ValueError("participant private text"), "ValueError"),
        (KeyError("participant_private_text"), "KeyError"),
        (RuntimeError("participant_id:suffix"), "RuntimeError"),
        (ValueError("provider_model_output_invalid:workspace_turn"), "provider_model_output_invalid:workspace_turn"),
    ],
)
def test_error_codes_preserve_safe_app_codes(error, expected):
    from scripts.prompt_lab.worker import error_fields

    error.detail = "participant private text"
    assert error_fields(error) == {"status": "failed", "failure_code": expected}


@pytest.mark.parametrize(
    "message,module",
    [
        ("deadlock detected by _ModuleLock('litellm.rust_bridge.catalog') at 123", "litellm.rust_bridge.catalog"),
        ("deadlock detected by _ModuleLock('app.services.candidate_workspace_assistant_turn') at 123", "app.services.candidate_workspace_assistant_turn"),
        ("PRIVATE_SENTINEL", None),
        ("deadlock detected by _ModuleLock('PRIVATE_SENTINEL text') at 123", None),
        ("deadlock detected by _ModuleLock('app.services.candidate_workspace_assistant_turn') at 123\nPRIVATE_SENTINEL", None),
    ],
)
def test_failed_case_records_only_deadlock_module(export, tmp_path, monkeypatch, message, module):
    from importlib._bootstrap import _DeadlockError
    from scripts.prompt_lab import worker
    from scripts.prompt_lab.cases import input_hash
    from prompt_lab_fixtures import case_for

    case = case_for(export[0], turn=1)
    path = tmp_path / "frozen.json"
    write_json(path, {"frozen": {"value": {}}})
    frozen = dict(status="ok", path=str(path), input_sha256=input_hash(case))
    config = dict(
        arm="production",
        arm_sha="a" * 40,
        harness_sha="b" * 40,
        tree=str(Path(__file__).resolve().parents[3]),
        runtime={},
        out=str(tmp_path / "run"),
        workers=1,
        dry_run=False,
    )

    def fail(*args):
        raise _DeadlockError(message)

    monkeypatch.setattr(worker, "get_adapter", lambda _: SimpleNamespace(run=fail))
    result = worker.run_item(case, 1, frozen, config, RateLimitGuard(multiprocessing.get_context("spawn")))
    assert result["status"] == "failed"
    assert result["failure_code"] == "_DeadlockError"
    assert result.get("detail") == ({"module": module} if module else None)
    stored = json.loads((Path(config["out"]) / "results/assistant/production-1.json").read_text())
    assert stored == result
    assert "PRIVATE_SENTINEL" not in json.dumps(stored)


@pytest.mark.parametrize("field", ["secrets"])
@pytest.mark.parametrize(
    ("variable", "code"),
    [
        ("AIW_PROVIDER_REQUEST_TIMEOUT_SECONDS", "runtime_env_unresolved"),
        ("AIW_SESSION_EXECUTOR_BACKEND", "runtime_env_unresolved"),
        ("AIW_UNKNOWN_BEHAVIOR", "runtime_env_unclassified"),
    ],
)
def test_runtime_rejects_unresolved_or_unclassified_environment(monkeypatch, field, variable, code):
    from scripts.prompt_lab import runtime

    entry = dict(name=variable, **({"value": "${TIMEOUT}"} if field == "environment" else {"valueFrom": "fixture-arn"}))
    monkeypatch.setattr(
        runtime,
        "git",
        lambda *args: json.dumps(dict(containerDefinitions=[{"name": "worker", field: [entry]}])),
        raising=False,
    )
    with pytest.raises(LabError, match=code) as error:
        runtime.build_runtime("a" * 40)
    assert error.value.detail == dict(
        variable=variable, source=f"{'a' * 40}:deploy/aws/ecs/task-definitions/worker.json#{field}"
    )


def test_production_task_definitions_build_safe_worker_environments(tmp_path, monkeypatch):
    import os
    import socket
    from app.core.config import get_settings
    from app.services.candidate_workspace_tool_registry import tool_definitions_for_model
    from prompt_lab_fixtures import fixture_runtime
    from scripts.prompt_lab import worker
    from scripts.prompt_lab.adapters.assistant_state import ScratchDatabase

    snapshot = fixture_runtime(tmp_path)
    monkeypatch.setattr(os, "environ", os.environ.copy())
    monkeypatch.setattr(sys, "dont_write_bytecode", sys.dont_write_bytecode)
    monkeypatch.setattr(worker.logging, "disable", lambda *_: None)
    monkeypatch.setattr(worker, "select_tree", lambda _: get_settings.cache_clear())
    monkeypatch.setattr(worker, "verify_app_tree", lambda _: None)
    monkeypatch.setattr(worker, "install_transport_guard", lambda _: None)
    monkeypatch.setattr(worker.signal, "signal", lambda *args: None)
    # The dry-run command blocks sockets for the worker process; restore them for later tests.
    monkeypatch.setattr(socket.socket, "connect", socket.socket.connect)
    monkeypatch.setattr(socket, "create_connection", socket.create_connection)

    def inspect(*args):
        artifact_modes = None
        root = get_settings().session_artifacts_dir
        if root:
            directory = Path(root)
            assert directory.is_relative_to(tmp_path)
            results = directory / "synthetic-session" / "sql_results"
            results.mkdir(parents=True)
            result = results / "q1.csv"
            result.write_text("count\n1\n")
            artifact_modes = [path.stat().st_mode & 0o777 for path in (directory, results.parent, results, result)]
        return dict(
            environment={key: value for key, value in os.environ.items() if key.startswith("AIW_")},
            tools=[tool.name for tool in tool_definitions_for_model("gemini/gemini-3.8-flash")],
            artifact_modes=artifact_modes,
        )

    monkeypatch.setattr(worker, "run_batch", inspect)
    try:
        for service, environment in snapshot["environment"].items():
            assert set(environment) == {"apply", "lab", "ignored"}
            assert environment["apply"]["AIW_SESSION_EXECUTOR_BACKEND"] == dict(
                value="disabled",
                source=f"{snapshot['production_sha']}:deploy/aws/ecs/task-definitions/{service}.json#environment",
            )
            assert environment["lab"]["AIW_RUNTIME_ENV"]["production"] == "production"
            assert environment["lab"]["AIW_SESSION_ARTIFACTS_DIR"]["production"] == "/tmp/session_artifacts"
            assert environment["lab"]["AIW_LITELLM_BASE_URL"]["production"] == "placeholder"
            assert environment["lab"]["AIW_LITELLM_API_KEY"]["production"] == "secret"
            assert "AIW_GIT_SHA" in environment["ignored"]
            assert isinstance(environment["ignored"], list)
            assert all(isinstance(name, str) for name in environment["ignored"])
            assert "${" not in json.dumps(environment)
            # Neither caller flags nor ignored production values may reach arm code.
            os.environ["AIW_FIXTURE_SCORING_ENABLED"] = "true"
            os.environ["AIW_RUNTIME_ENV"] = "production"
            os.environ["AIW_MANAGED_SECRETS_REQUIRED"] = "true"
            for name, value in (
                ("AIW_LITELLM_BASE_URL", "http://lab-transport.invalid"),
                ("AIW_LITELLM_API_KEY", "lab-transport-secret"),
            ):
                if service == "api":
                    os.environ[name] = value
                else:
                    os.environ.pop(name, None)
            commands = iter([dict(action="run", config=dict(dry_run=True), cases=[], freezes={}), dict(action="stop")])
            sent = []
            connection = SimpleNamespace(send=sent.append, recv=lambda: next(commands), close=lambda: None)
            scratch = ScratchDatabase(tmp_path / service, "production") if service == "api" else None
            if scratch:
                # This test inspects worker filesystem writes; lifecycle tests own schema migration.
                monkeypatch.setattr(scratch, "migrate", lambda _: None)
            worker.worker_main(connection, str(tmp_path), None, scratch=scratch, environment=environment)
            assert sent[1]["status"] == "ok", sent
            observed = sent[1]["value"]
            values = observed["environment"]
            assert not set(environment["ignored"]) & values.keys()
            assert values.keys() - {"AIW_TEST_ADMIN_URL"} == environment["apply"].keys() | environment["lab"].keys()
            assert values["AIW_RUNTIME_ENV"] == "dev"
            for name in (
                "AIW_MANAGED_SECRETS_ENABLED",
                "AIW_MANAGED_SECRETS_REQUIRED",
                "AIW_CLOUDWATCH_METRICS_ENABLED",
                "AIW_TELEMETRY_ENABLED",
            ):
                assert values[name] == "false"
            assert values["AIW_OBJECT_STORAGE_BACKEND"] == "disabled"
            assert values["AIW_ANALYTICS_DELIVERY_MODE"] == "disabled"
            assert values["AIW_TELEMETRY_OTLP_ENDPOINT"] == ""
            assert values["AIW_MODEL_PROVIDER"] == "litellm"
            assert "AIW_WORKER_CONCURRENCY" not in values
            assert values["AIW_DATABASE_URL"] == (scratch.url if scratch else "sqlite:///:memory:")
            assert values["AIW_DATABASE_OWNER_URL"] == (scratch.owner_url if scratch else "sqlite:///:memory:")
            assert values["AIW_SESSION_ARTIFACTS_DIR"] == (str(scratch.artifacts_dir) if scratch else "")
            assert observed["artifact_modes"] == ([0o700, 0o700, 0o700, 0o600] if scratch else None)
            if scratch:
                assert not scratch.artifacts_dir.exists()
            assert values["AIW_LITELLM_BASE_URL"] == (
                "http://lab-transport.invalid" if service == "api" else "http://prompt-lab.invalid"
            )
            assert values["AIW_LITELLM_API_KEY"] == ("lab-transport-secret" if service == "api" else "prompt-lab-dry")
            assert "lab-transport-secret" not in json.dumps(snapshot)
            assert "shell" not in observed["tools"]
    finally:
        get_settings.cache_clear()


def test_runtime_rejects_unclassified_literal(monkeypatch):
    from scripts.prompt_lab.runtime import production_environment
    from scripts.prompt_lab import runtime

    row = dict(name="AIW_FUTURE_SETTING", value="false")
    monkeypatch.setattr(
        runtime, "git", lambda *args: json.dumps(dict(containerDefinitions=[dict(name="worker", environment=[row])]))
    )
    with pytest.raises(LabError, match="runtime_env_unclassified") as error:
        production_environment(Path("."), "a" * 40)
    assert error.value.detail == dict(
        variable="AIW_FUTURE_SETTING", source=f"{'a' * 40}:deploy/aws/ecs/task-definitions/worker.json#environment"
    )


@pytest.mark.parametrize("block", ["environment", "secrets"])
def test_runtime_omits_ignored_values_and_redacts_lab_credentials(monkeypatch, block):
    from scripts.prompt_lab import runtime

    def task(tree, command, source):
        return json.dumps(
            dict(
                containerDefinitions=[
                    dict(
                        name=Path(source).stem,
                        **{
                            block: [
                                dict(name=name, value="PRIVATE_SENTINEL", valueFrom="PRIVATE_SENTINEL")
                                for name in (
                                    "AIW_APP_BASE_URL",
                                    "AIW_LITELLM_API_KEY",
                                    "AIW_DATABASE_URL",
                                    "AIW_REDIS_URL",
                                )
                            ],
                            **(
                                {"secrets": [dict(name="AIW_MODEL_PROVIDER", valueFrom="PRIVATE_SENTINEL")]}
                                if block == "environment"
                                else {}
                            ),
                        },
                    )
                ]
            )
        )

    monkeypatch.setattr(runtime, "git", task)
    environment = runtime.production_environment(Path("."), "a" * 40)
    assert "PRIVATE_SENTINEL" not in json.dumps(environment)
    for service in environment.values():
        assert service["ignored"] == ["AIW_APP_BASE_URL"]
        assert service["lab"]["AIW_LITELLM_API_KEY"]["production"] == "secret"
        assert service["lab"]["AIW_MODEL_PROVIDER"]["value"] == "litellm"


def test_runtime_rejects_literal_non_litellm_production_provider(monkeypatch):
    from scripts.prompt_lab import runtime

    monkeypatch.setattr(
        runtime,
        "git",
        lambda *args: json.dumps(
            dict(
                containerDefinitions=[dict(name="worker", environment=[dict(name="AIW_MODEL_PROVIDER", value="smoke")])]
            )
        ),
    )
    with pytest.raises(LabError, match="runtime_model_provider_unsupported") as error:
        runtime.production_environment(Path("."), "a" * 40)
    assert error.value.detail["variable"] == "AIW_MODEL_PROVIDER"


@pytest.mark.parametrize("text", ["rate_limit_exceeded", "rate_limit_error", "RESOURCE_EXHAUSTED"])
def test_rate_limit_gateway_codes(text):
    from scripts.prompt_lab.guard import is_rate_limit

    assert is_rate_limit(RuntimeError(text))
    assert is_rate_limit(type("GatewayRateLimitFailure", (Exception,), {})())


def test_input_change_after_freeze_stops_before_adapter(tmp_path, monkeypatch):
    from scripts.prompt_lab import worker
    from scripts.prompt_lab.cases import Case, input_hash

    source = tmp_path / "input"
    source.write_text("original")
    case = Case(
        id="changed",
        agent="assistant",
        origin="hand_written",
        input=dict(export=str(source), pid="P01", task=1, turn=1),
    )
    frozen = dict(status="ok", input_sha256=input_hash(case))
    source.write_text("changed")
    config = dict(
        arm="production",
        arm_sha="a" * 40,
        harness_sha="b" * 40,
        tree=str(Path(__file__).resolve().parents[3]),
        runtime={},
        out=str(tmp_path / "run"),
        workers=1,
        dry_run=True,
    )
    monkeypatch.setattr(worker, "get_adapter", lambda _: pytest.fail("ran changed input"))
    result = worker.run_item(case, 1, frozen, config, RateLimitGuard(multiprocessing.get_context("spawn")))
    assert (result["status"], result["failure_code"]) == ("unavailable", "input_changed_after_freeze")


def test_call_semaphore_is_shared_across_items(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, Lock
    from app.providers.contracts import ProviderOutput
    from app.providers.llm_call_context import LLMCallContext
    from scripts.prompt_lab import worker
    from prompt_lab_fixtures import fixture_runtime

    config = dict(
        arm="production",
        tree=str(tmp_path),
        runtime=fixture_runtime(tmp_path),
        out=str(tmp_path),
        workers=2,
        dry_run=True,
    )
    factories = [worker.context(SimpleNamespace(agent="assistant"), config, None).provider_factory for _ in range(3)]
    release, full, lock = Event(), Event(), Lock()
    active = maximum = 0

    def invoke(*args, **kwargs):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
            if active == 2:
                full.set()
        assert release.wait(5)
        with lock:
            active -= 1
        return ProviderOutput(content="{}", model="fixture", provider="stub", latency_ms=0)

    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = [
            pool.submit(
                Recorder(SimpleNamespace(evaluate_structured=invoke), factories[n % 3], "assistant").evaluate_structured,
                "",
                context=LLMCallContext(tenant_id="test", purpose="fixture"),
            )
            for n in range(12)
        ]
        assert full.wait(5)
        release.set()
        for future in futures:
            future.result()
    assert maximum == 2


def test_worker_does_not_send_foreign_exception_detail(monkeypatch, tmp_path):
    import os
    from sqlalchemy import event
    from scripts.prompt_lab import worker

    sent = []
    failure = RuntimeError("provider_litellm_base_url_missing")
    failure.detail = "PRIVATE_DETAIL_SENTINEL"

    def fail(*args, **kwargs):
        raise failure

    monkeypatch.setattr(worker, "build_runtime", fail)
    monkeypatch.setattr(worker, "select_tree", lambda _: None)
    monkeypatch.setattr(event, "listen", lambda *args: None)
    monkeypatch.setattr(worker.logging, "disable", lambda *_: None)
    monkeypatch.setattr(sys, "dont_write_bytecode", sys.dont_write_bytecode)
    for key in ("AIW_DATABASE_URL", "AIW_DATABASE_OWNER_URL", "LITELLM_MODE", "LITELLM_LOCAL_MODEL_COST_MAP"):
        monkeypatch.setenv(key, os.environ.get(key, ""))
    connection = SimpleNamespace(
        send=sent.append, recv=lambda: dict(action="runtime", sha="a" * 40, policy=None), close=lambda: None
    )
    from prompt_lab_fixtures import fixture_runtime

    with monkeypatch.context() as environment_patch:
        environment_patch.setattr(os, "environ", os.environ.copy())
        worker.worker_main(
            connection,
            str(Path(__file__).resolve().parents[3]),
            None,
            environment=fixture_runtime(tmp_path)["environment"]["worker"],
        )
    assert sent == [
        {"status": "ready"},
        {"status": "failed", "failure_code": "provider_litellm_base_url_missing", "detail": None},
    ]


def test_cold_live_worker_imports_before_concurrent_cases(export, tmp_path):
    import os
    import subprocess
    from prompt_lab_fixtures import case_for, fixture_runtime
    from scripts.prompt_lab.cases import input_hash

    runtime = fixture_runtime(tmp_path)
    case = case_for(export[0])
    cases = [case.model_copy(update={"id": f"assistant-{index}"}) for index in range(7)]
    frozen = tmp_path / "frozen.json"
    write_json(frozen, {"frozen": {"value": {"boundary_at": "2026-10-04T10:00:00+00:00"}}})
    config = dict(
        arm="production",
        arm_sha="a" * 40,
        harness_sha="b" * 40,
        tree=str(Path(__file__).resolve().parents[3]),
        runtime=runtime,
        out=str(tmp_path / "cold"),
        workers=8,
        repeats=2,
        dry_run=False,
    )
    payload = dict(
        config=config,
        cases=[case.model_dump(mode="json") for case in cases],
        freezes={
            case.id: dict(status="ok", path=str(frozen), input_sha256=input_hash(case)) for case in cases
        },
        environment=runtime["environment"]["api"],
    )
    for offset in range(3):
        payload["cases"] = [case.model_dump(mode="json") for case in cases[offset:] + cases[:offset]]
        child = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("prompt_lab_import_probe.py"))],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            cwd=tmp_path,
            env={
                # Preserve interpreter loaders without inheriting application config.
                **{
                    name: os.environ[name]
                    for name in (
                        "PATH",
                        "LD_LIBRARY_PATH",
                        "LD_PRELOAD",
                        "PYTHONHOME",
                        "DYLD_LIBRARY_PATH",
                        "DYLD_FALLBACK_LIBRARY_PATH",
                        "DYLD_FRAMEWORK_PATH",
                        "DYLD_FALLBACK_FRAMEWORK_PATH",
                        "DYLD_INSERT_LIBRARIES",
                    )
                    if name in os.environ
                },
                "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            timeout=60,
        )
        assert child.returncode == 0, child.stderr
        result = json.loads(child.stdout)
        assert len(result["ready"]) == 1, result
        ready = result["ready"][0]
        assert ready["complete"], result
        assert ready["import_threads"] and all(
            event == [True, "PRODUCTION", "True"] for event in ready["import_threads"]
        ), result
        assert (ready["mode"], ready["local_cost_map"]) == ("PRODUCTION", "True"), result
        assert result["case_states"] == [True] * 14, result
        assert result["forbidden_io"] == [], result
        assert [message["status"] for message in result["messages"]] == ["ready", "ok"], result
        # The probe has no scratch database, so each concurrent case stops at the assistant's first database step.
        assert {
            (row["agent"], row["failure_code"], row["calls"]) for row in result["messages"][1]["value"]
        } == {("assistant", "scratch_database_not_configured", 0)}, result


@pytest.mark.parametrize("stop_before_call", [False, True])
def test_model_mismatch_stops_later_items_without_mislabeling_them(tmp_path, monkeypatch, stop_before_call):
    from app.providers.contracts import ProviderOutput
    from app.providers.llm_call_context import LLMCallContext
    from scripts.prompt_lab import worker
    from scripts.prompt_lab.cases import Case, input_hash
    from prompt_lab_fixtures import fixture_runtime
    from scripts.prompt_lab.adapters.base import Output

    source = tmp_path / "input"
    source.write_text("{}")
    case = Case(
        id="mismatch",
        agent="assistant",
        origin="hand_written",
        input=dict(export=str(source), pid="P01", task=1, turn=1),
    )
    path = tmp_path / "frozen.json"
    write_json(path, {"frozen": {"value": {}}})
    freezes = {case.id: dict(status="ok", input_sha256=input_hash(case), path=str(path))}

    def run(case, frozen, ctx):
        response = ProviderOutput(content="{}", model="expected", model_served="wrong", provider="stub", latency_ms=0)
        if stop_before_call:
            for _ in range(5):
                ctx.provider_factory.guard.rate_limited()
        try:
            Recorder(
                SimpleNamespace(evaluate_structured=lambda *a, **k: response), ctx.provider_factory, "assistant"
            ).evaluate_structured("", context=LLMCallContext(tenant_id="test", purpose="candidate_workspace_assistant_turn"))
        except LabError:
            return Output(output={"partial": True})
        pytest.fail("accepted a stopped call or a wrong served model")

    monkeypatch.setattr(worker, "get_adapter", lambda _: SimpleNamespace(run=run))
    config = dict(
        arm="production",
        arm_sha="a" * 40,
        harness_sha="b" * 40,
        tree=str(Path(__file__).resolve().parents[3]),
        runtime=fixture_runtime(tmp_path),
        out=str(tmp_path / "run"),
        repeats=3,
        workers=1,
        dry_run=False,
    )
    rows = worker.run_batch([case], freezes, config, RateLimitGuard(multiprocessing.get_context("spawn")))
    first = "guard_stopped" if stop_before_call else "served_model_mismatch"
    reason = "rate_limit_guard_stopped" if stop_before_call else "served_model_mismatch"
    assert [row["failure_code"] for row in rows] == [first, "guard_stopped", "guard_stopped"]
    assert all(row["output"] == {"guard_reason": reason} and not row["calls"] for row in rows[1:])
    if stop_before_call:
        assert rows[0]["output"] == {"partial": True, "guard_reason": reason}


def test_database_guard_is_thread_local_to_assistant():
    from concurrent.futures import ThreadPoolExecutor
    from sqlalchemy import create_engine, event, text
    from sqlalchemy.pool import NullPool
    from scripts.prompt_lab.worker import ASSISTANT_DATABASE, forbid_database

    # Close each SQLite connection in its owning thread; this test stores no data.
    engine = create_engine("sqlite:///:memory:", poolclass=NullPool)
    event.listen(engine, "before_cursor_execute", forbid_database)

    def read():
        with engine.connect() as db:
            return db.scalar(text("SELECT 1"))

    try:
        with pytest.raises(LabError, match="scratch_database_not_configured"):
            read()
        token = ASSISTANT_DATABASE.set(True)
        try:
            assert read() == 1
            with ThreadPoolExecutor(1) as pool, pytest.raises(LabError, match="scratch_database_not_configured"):
                pool.submit(read).result()
        finally:
            ASSISTANT_DATABASE.reset(token)
        with pytest.raises(LabError, match="scratch_database_not_configured"):
            read()
    finally:
        engine.dispose()


def test_worker_close_kills_after_bounded_terminate_and_closes_pipe():
    from scripts.prompt_lab.runner import Worker

    events = []

    class Process:
        alive = True

        def is_alive(self):
            return self.alive

        def join(self, timeout=None):
            assert timeout is not None
            events.append("join")

        def terminate(self):
            events.append("terminate")

        def kill(self):
            events.append("kill")
            self.alive = False

    worker = Worker.__new__(Worker)
    worker.process = Process()
    worker.connection = SimpleNamespace(send=lambda _: None, close=lambda: events.append("close"))
    worker.scratch = SimpleNamespace(drop=lambda: events.append("drop"))
    worker.close()
    assert events == ["join", "terminate", "join", "kill", "join", "close", "drop"]
