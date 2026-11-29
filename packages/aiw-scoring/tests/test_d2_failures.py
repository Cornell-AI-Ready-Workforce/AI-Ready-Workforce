"""D2 failure recovery, concurrent execution and report regression tests."""

import base64
import json
import signal
import sys
import threading
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_d2_local import Fake, d2, dr
from test_d2_local import planned as planned
from test_engine_packet import A1

from aiw_scoring.engine_api import Response, TransportError
from aiw_scoring.step_scorer_control import RunControl


@pytest.fixture
def fast_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    class FastControl(RunControl):
        def __init__(self) -> None:
            super().__init__()
            self.cancelled.wait = lambda timeout=None: self.cancelled.is_set()

    monkeypatch.setattr(d2, "RunControl", FastControl)


def test_transport_down_is_not_cached_and_healthy_run_sends_again(
    planned: Path, fast_wait: None
) -> None:
    class Down:
        calls = 0

        def __init__(self) -> None:
            self.healthy = Fake()

        def send(self, body: bytes) -> Response | TransportError:
            request = json.loads(body)
            schema = request["response_format"]["json_schema"]["schema"]
            if A1 in request["messages"][0]["content"] and (
                "des_new_content" not in schema["properties"]
            ):
                self.calls += 1
                return TransportError("ConnectionError")
            return self.healthy.send(body)

    down = Down()
    for number in (1, 2):
        stopped = d2.run(planned, transport=down, max_workers=1)
        assert stopped["stop_code"] is None
        assert stopped["stopped"] == 1
        assert stopped["done"] == 5
        assert stopped["pending"] == 0
        assert not (planned / "results" / A1 / "library-cut.json").exists()
        folder = planned / "calls" / A1 / f"library-cut.stopped-{number}"
        assert list(folder.glob("*/reply.json"))
    assert down.calls > 0
    assert len(down.healthy.bodies) == 5
    healthy = Fake()
    assert d2.run(planned, transport=healthy, max_workers=1)["finished"] == 1
    assert len(healthy.bodies) == 1
    result = dr.report(planned)
    assert result["summary"]["pending_passes"] == 0
    assert {row["stopped"] for row in result["scan"]} == {0, 1, 2}
    assert any(row.get("error") for row in dr.call_receipts(planned))


def test_fatal_send_stops_run_and_main_exits_nonzero(
    planned: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Unauthorized:
        calls = 0

        def send(self, body: bytes) -> Response:
            self.calls += 1
            return Response(401, b"{}")

    wire = Unauthorized()
    for name in d2.ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(d2, "credentials", lambda path: ("fixture", "fixture"))
    monkeypatch.setattr(d2, "preflight", lambda *args: None)
    monkeypatch.setattr(d2, "LiteLLMTransport", lambda *args: wire)
    monkeypatch.setattr(sys, "argv", ["d2_local", "run", "--out", str(planned),
                                    "--env-file", "fixture", "--max-workers", "1"])
    assert d2.main() != 0
    assert wire.calls == 1
    assert not list(planned.glob("results/*/*.json"))
    assert list(planned.glob("calls/*/*.stopped-1/*/reply.json"))


def test_concurrent_tasks_share_control_and_match_sequential_tables(
    planned: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = tmp_path / "parallel"
    d2.write_json(other / "manifest.json", d2.read_json(planned / "manifest.json"))
    d2.run(planned, transport=Fake(), max_workers=1)
    expected = dr.report(planned)["comparisons"]
    original = d2.run_dimension
    controls: list[Any] = []
    lock = threading.Lock()
    barrier = threading.Barrier(4)

    def observed(*args: Any, **kwargs: Any) -> Any:
        with lock:
            controls.append(kwargs["control"])
            index = len(controls)
        if index <= 4:
            barrier.wait(timeout=10)
        return original(*args, **kwargs)

    monkeypatch.setattr(d2, "run_dimension", observed)
    assert d2.run(other, transport=Fake(), max_workers=4)["finished"] == 6
    assert len(controls) == 6
    assert all(control is controls[0] for control in controls)
    assert dr.report(other)["comparisons"] == expected


def test_recoverable_judge_failure_gets_one_recovery_with_same_budget(
    planned: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Invalid:
        calls = 0

        def send(self, body: bytes) -> Response:
            self.calls += 1
            return Response(200, b'{"choices":[{"message":{"content":"{}"}}]}')

    original = d2.run_dimension
    budgets: list[Any] = []
    results: list[Any] = []

    def observed(*args: Any, **kwargs: Any) -> Any:
        budgets.append(kwargs.get("budget"))
        result = original(*args, **kwargs)
        results.append(result)
        return result

    monkeypatch.setattr(d2, "run_dimension", observed)
    wire = Invalid()
    summary = d2.run(planned, transport=wire, max_workers=1)
    assert summary["failed"] == 6
    assert summary["stop_code"] is None
    assert wire.calls == 36
    assert len(results) == 12
    for index in range(0, 12, 2):
        assert budgets[index] is None
        assert budgets[index + 1] is results[index].budget
    assert all(len(d2.read_json(path)["stages"]) == 6
               for path in planned.glob("results/*/*.json"))


def test_report_missing_pass_counts_and_missing_item_is_loud(planned: Path) -> None:
    d2.run(planned, transport=Fake(), max_workers=1)
    path = planned / "results" / A1 / "A.json"
    d2.write_json(path, {"cell": None, "failure": "invalid_answer", "stages": []})
    result = dr.report(planned)
    assert result["summary"]["failed_passes"] == 1
    assert result["summary"]["failure_codes"] == {"invalid_answer": 1}
    assert result["summary"]["items_compared"] == 7
    assert result["summary"]["gates_compared"] == 3
    assert result["summary"]["items_excluded"] == ["des_11", "des_3"]
    for row in result["comparisons"]:
        expected = 2 if row["pair"] == "B:library-cut" else 1
        assert row["compared"] == row["agree"] == expected
        assert row["missing"] == 2 - expected
    path = planned / "results" / A1 / "B.json"
    value = d2.read_json(path)
    source = d2.load_manifest(planned)["items"]["des_1"]
    del value["cell"]["raw_answer"][source]
    d2.write_json(path, value)
    with pytest.raises(KeyError):
        dr.report(planned)


def test_gate_status_set_answers_and_direction_are_separate(planned: Path) -> None:
    d2.run(planned, transport=Fake(), max_workers=1)
    path = planned / "results" / A1 / "B.json"
    value = d2.read_json(path)
    cell = value["cell"]
    cell["level"] += 1
    cell["gates"]["des_15"]["acts"] = ["synthetic-alternate"]
    manifest = d2.load_manifest(planned)
    source = manifest["items"]["des_1"]
    path_a = planned / "results" / A1 / "A.json"
    value_a = d2.read_json(path_a)
    value_a["cell"]["raw_answer"][source] = ["a1", "a2"]
    d2.write_json(path_a, value_a)
    cell["raw_answer"][source] = ["a2", "a1"]
    d2.write_json(path, value)
    rows = {(row["pair"], row["kind"], row["item"]): row
            for row in dr.report(planned)["comparisons"]}
    assert rows["A:B", "gate_status", "des_15"]["moved"] == 0
    assert rows["A:B", "gate_record", "des_15"]["moved"] == 1
    assert rows["A:B", "item_answer", "des_1"]["moved"] == 1
    assert rows["A:B", "item_answer_set", "des_1"]["moved"] == 0
    assert rows["A:B", "level", "description"]["up"] == 1
    assert rows["B:library-cut", "level", "description"]["down"] == 1


@pytest.mark.parametrize("change", ["runner", "engine", "context"])
def test_source_and_context_edits_refuse_before_send(
    planned: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    manifest = d2.load_manifest(planned)
    if change == "context":
        manifest["sessions"][A1]["inputs"]["arms"]["score-cut"]["context"]["extra"] = 1
        d2.write_json(planned / "manifest.json", manifest)
        expected = "input_hash_mismatch"
    else:
        receipt = deepcopy(manifest["code"])
        receipt["runner_sha256" if change == "runner" else "engine_probe"] = "changed"
        monkeypatch.setattr(d2, "source_receipt", lambda: receipt)
        expected = "plan_source_changed"
    fake = Fake()
    with pytest.raises(ValueError, match=expected):
        d2.run(planned, transport=fake, max_workers=1)
    assert not fake.bodies


@pytest.mark.parametrize("field", ["model", "reasoning_effort", "response_format"])
def test_request_hash_covers_binding_and_schema(planned: Path, field: str) -> None:
    manifest = d2.load_manifest(planned)
    value = manifest["sessions"][A1]["inputs"]["arms"]["score-cut"]
    rubric = d2.compile_unit(**manifest["units"]["score-cut"]).rubric
    body = d2.bodies(rubric, value)["description"]
    changed = deepcopy(body)
    changed[field] = "changed"
    assert d2.request_hashes(changed) != d2.request_hashes(body)
    changed = deepcopy(body)
    changed["metadata"]["nonce"] = "another"
    assert d2.request_hashes(changed) == d2.request_hashes(body)


def test_non_dict_reply_is_saved_before_metadata_read(planned: Path) -> None:
    class ArrayReply:
        def send(self, body: bytes) -> Response:
            return Response(200, b"[1]")

    summary = d2.run(planned, transport=ArrayReply(), max_workers=1)
    assert summary["failed"] == 6
    rows = dr.call_receipts(planned)
    assert rows
    assert all(base64.b64decode(row["reply"]["body"]) == b"[1]" for row in rows)
    assert all(row["served_model"] is None for row in rows)


def test_content_reasoning_fields_and_proxy_retries_are_reported(planned: Path) -> None:
    class Reasoning(Fake):
        def send(self, body: bytes) -> Response:
            reply = super().send(body)
            envelope = json.loads(reply.body)
            envelope["choices"][0]["message"]["reasoning_content"] = (
                "des_new_content des_steps Description item 3; item 11"
            )
            return Response(200, json.dumps(envelope).encode(),
                            {"X-Litellm-Attempted-Retries": "2"})

    d2.run(planned, transport=Reasoning(), max_workers=1)
    result = dr.report(planned)
    assert result["summary"]["proxy_retries_total"] == 12
    assert result["summary"]["proxy_retries_per_pass"] == {"A": 4, "B": 4, "library-cut": 4}
    for row in result["scan"]:
        assert row["reasoning_explicit_references"] == 3
        assert row["reasoning_ambiguous_numbers"] == 1
        assert row["reasoning_removed_fields"] == 0
        assert row["content_explicit_references"] == (0 if row["pass"] == "library-cut" else 2)


def test_unfinished_reservations_name_count_and_folders(planned: Path) -> None:
    folders = [planned / "calls" / A1 / name / "1" for name in ("A", "B")]
    for folder in folders:
        d2.write_json(folder / "reply.json", {"request_sha256": "reserved"})
    fake = Fake()
    with pytest.raises(ValueError) as error:
        d2.run(planned, transport=fake, max_workers=1)
    assert "unfinished_send_requires_review:2:" in str(error.value)
    assert all(str(folder) in str(error.value) for folder in folders)
    assert not fake.bodies


@pytest.mark.parametrize("statuses", [(429,), (500, 500, 500, 500, 429, 429)])
def test_http_budget_exhaustion_is_not_cached(
    planned: Path, fast_wait: None, statuses: tuple[int, ...]
) -> None:
    class Rejected:
        calls = 0

        def send(self, body: bytes) -> Response:
            status = statuses[self.calls % len(statuses)]
            self.calls += 1
            return Response(status, b"{}")

    rejected = Rejected()
    stopped = d2.run(planned, transport=rejected, max_workers=1)
    assert not list(planned.glob("results/*/*.json"))
    assert stopped["stop_code"] is None
    assert stopped["stopped"] == 6
    assert rejected.calls == 36
    assert len(list(planned.glob("calls/*/*.stopped-1"))) == 6
    healthy = Fake()
    assert d2.run(planned, transport=healthy, max_workers=1)["finished"] == 6
    assert len(healthy.bodies) == 6
    assert {row["stopped"] for row in dr.report(planned)["scan"]} == {0, 1}


@pytest.mark.parametrize("mode", ["keyboard", "sigint", "sigterm"])
def test_completion_interrupt_stops_queued_sends(
    planned: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    interrupted = threading.Event()
    original_run = d2.run_dimension
    original_completed = d2.as_completed
    controls: list[Any] = []
    signum = signal.SIGTERM if mode == "sigterm" else signal.SIGINT
    previous_handler = signal.getsignal(signum)

    class Observed(Fake):
        sends_after_interrupt = 0

        def send(self, body: bytes) -> Response:
            if interrupted.is_set():
                self.sends_after_interrupt += 1
            return super().send(body)

    def gated_run(*args: Any, **kwargs: Any) -> Any:
        control = kwargs["control"]
        controls.append(control)
        if len(controls) > 1:
            control.cancelled.wait(timeout=5)
        return original_run(*args, **kwargs)

    def interrupting(futures: Any) -> Any:
        iterator = original_completed(futures)
        yield next(iterator)
        interrupted.set()
        if mode == "keyboard":
            raise KeyboardInterrupt
        handler = signal.getsignal(signum)
        assert callable(handler)
        handler(signum, None)
        yield from iterator

    monkeypatch.setattr(d2, "run_dimension", gated_run)
    monkeypatch.setattr(d2, "as_completed", interrupting)
    wire = Observed()
    if mode == "keyboard":
        with pytest.raises(KeyboardInterrupt):
            d2.run(planned, transport=wire, max_workers=1)
    else:
        summary = d2.run(planned, transport=wire, max_workers=1)
        assert summary["stop_code"] == "cancelled"
        assert summary["pending"] == 5
    assert wire.sends_after_interrupt == 0
    assert len(wire.bodies) == 1
    assert len(list(planned.glob("results/*/*.json"))) == 1
    assert controls[0].reason == "cancelled"
    assert controls[0].cancelled.is_set()
    assert len(list(planned.glob("calls/*/*"))) == 1
    assert signal.getsignal(signum) == previous_handler


def test_incomplete_removed_fields_refuses_plan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from local_run_fixture import make_world

    _, snapshot = make_world(tmp_path, monkeypatch)
    original_units = d2.units
    original_compile = d2.compile_unit
    units_built = False

    def units() -> dict:
        nonlocal units_built
        value = original_units()
        units_built = True
        return value

    def incomplete(*args: Any, **kwargs: Any) -> Any:
        unit = original_compile(*args, **kwargs)
        spec = unit.rubric.specification
        if units_built and any(row["id"] == "des_3" for row in spec["items"]):
            spec = dict(spec)
            spec["items"] = [row for row in spec["items"] if row["id"] != "des_3"]
            return SimpleNamespace(rubric=SimpleNamespace(specification=spec))
        return unit

    monkeypatch.setattr(d2, "units", units)
    monkeypatch.setattr(d2, "compile_unit", incomplete)
    out = tmp_path / "incomplete"
    with pytest.raises(ValueError, match="removed_fields_incomplete"):
        d2.plan(snapshot, out, people=1)
    assert not (out / "manifest.json").exists()


def test_nonfatal_stopped_main_exits_nonzero(
    planned: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class BadRequest:
        calls = 0

        def send(self, body: bytes) -> Response:
            self.calls += 1
            return Response(400, b"{}")

    wire = BadRequest()
    for name in d2.ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(d2, "credentials", lambda path: ("fixture", "fixture"))
    monkeypatch.setattr(d2, "preflight", lambda *args: None)
    monkeypatch.setattr(d2, "LiteLLMTransport", lambda *args: wire)
    monkeypatch.setattr(sys, "argv", ["d2_local", "run", "--out", str(planned),
                                    "--env-file", "fixture", "--max-workers", "1"])
    assert d2.main() == 2
    assert wire.calls == 6
    assert not list(planned.glob("results/*/*.json"))


@pytest.mark.parametrize("reason", ["authentication_failed", "cancelled"])
def test_stopped_invalid_reply_is_replayed_without_a_new_send(
    planned: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    controls: list[RunControl] = []

    class ObservedControl(RunControl):
        def __init__(self) -> None:
            super().__init__()
            controls.append(self)

    class StopInvalid:
        calls = 0

        def send(self, body: bytes) -> Response:
            self.calls += 1
            controls[-1].stop(reason)
            return Response(200, b'{"choices":[{"message":{"content":"{}"}}]}',
                            {"x-litellm-attempted-retries": "2"})

    monkeypatch.setattr(d2, "RunControl", ObservedControl)
    sid = next(iter(d2.load_manifest(planned)["sessions"]))
    result_path = planned / "results" / sid / "A.json"
    stopped_folder = planned / "calls" / sid / "A.stopped-1"
    bad = StopInvalid()
    first = d2.run(planned, transport=bad, max_workers=1)
    assert not result_path.exists()
    assert first["stop_code"] == reason
    assert first["stopped"] == 1
    assert bad.calls == 1
    saved = d2.read_json(stopped_folder / "1" / "reply.json")
    assert base64.b64decode(saved["reply"]["body"]) == (
        b'{"choices":[{"message":{"content":"{}"}}]}'
    )

    healthy = Fake()
    second = d2.run(planned, transport=healthy, max_workers=1)
    assert second["done"] == 6
    assert second["stopped"] == 0
    assert len(healthy.bodies) == 6
    assert len(healthy.bodies[0]["messages"]) == 3
    replayed = d2.read_json(planned / "calls" / sid / "A" / "1" / "reply.json")
    assert replayed["reply"] == saved["reply"]
    assert (stopped_folder / "1" / "reply.json").exists()
    result = d2.read_json(result_path)
    assert result["cell"] is not None
    assert result["stages"][0]["validation"] == "failed"
    assert result["stages"][1]["result"] == "accepted"
    summary = dr.report(planned)["summary"]
    assert summary["reply_count"] == 7
    assert summary["proxy_retries_total"] == 2
