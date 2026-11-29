"""D3 resumes durable replies and retries failed passes without losing evidence."""

import json
from pathlib import Path
from typing import Any

import pytest
from test_d2_delegation import DelegationFake, d2, dr
from test_d2_delegation import delegation_plan as delegation_plan
from test_d2_failures import fast_wait as fast_wait

from aiw_scoring.engine_api import Response, TransportError
from aiw_scoring.step_scorer_control import RunControl


def test_stopped_pass_sends_again_and_keeps_scan(
    delegation_plan: Path, fast_wait: None
) -> None:
    class Down:
        def send(self, body: bytes) -> TransportError:
            return TransportError("SyntheticTimeout", timeout=True)

    assert d2.run(delegation_plan, transport=Down(), max_workers=1)["stopped"] == 6
    fake = DelegationFake()
    assert d2.run(delegation_plan, transport=fake, max_workers=1)["done"] == 6
    assert len(fake.bodies) == 6
    summary = dr.report(delegation_plan)["summary"]
    assert summary["pending_passes"] == 0
    assert summary["stopped_passes"] == []
    assert any(row["stopped"] == 1 for row in dr.report(delegation_plan)["scan"])


def test_completed_reply_replays_without_send(
    delegation_plan: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = d2.derive_cell

    def interrupted(*args: Any, **kwargs: Any) -> Any:
        raise KeyboardInterrupt

    fake = DelegationFake()
    monkeypatch.setattr(d2, "derive_cell", interrupted)
    with pytest.raises(KeyboardInterrupt):
        d2.run(delegation_plan, transport=fake, max_workers=1)
    assert len(fake.bodies) == 1
    monkeypatch.setattr(d2, "derive_cell", original)
    assert d2.run(delegation_plan, transport=fake, max_workers=1)["done"] == 6
    assert len(fake.bodies) == 6


def test_stopped_invalid_reply_replays_then_reasks(
    delegation_plan: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controls = []

    class Observed(RunControl):
        def __init__(self) -> None:
            super().__init__()
            controls.append(self)

    class Stop:
        def send(self, body: bytes) -> Response:
            controls[-1].stop("cancelled")
            return Response(200, b'{"choices":[{"message":{"content":"{}"}}]}')

    monkeypatch.setattr(d2, "RunControl", Observed)
    assert d2.run(delegation_plan, transport=Stop(), max_workers=1)["stopped"] == 1
    fake = DelegationFake()
    assert d2.run(delegation_plan, transport=fake, max_workers=1)["done"] == 6
    assert len(fake.bodies) == 6
    assert len(fake.bodies[0]["messages"]) == 3
    assert dr.report(delegation_plan)["summary"]["reply_count"] == 7


@pytest.mark.parametrize("change,code", [
    ("request", "request_hash_mismatch"),
    ("input", "input_hash_mismatch"),
    ("reserved", "unfinished_send_requires_review"),
])
def test_tampering_and_unresolved_send_refuse(
    delegation_plan: Path, change: str, code: str
) -> None:
    manifest = d2.load_manifest(delegation_plan)
    sid = next(iter(manifest["sessions"]))
    if change == "request":
        manifest["sessions"][sid]["hashes"]["library-cut"]["delegation"] = "tampered"
    elif change == "input":
        manifest["sessions"][sid]["inputs"]["arms"]["score-cut"]["context"]["extra"] = 1
    else:
        d2.write_json(delegation_plan / "calls" / sid / "A/1/reply.json",
                      dict(request_sha256="reserved"))
    d2.write_json(delegation_plan / "manifest.json", manifest)
    fake = DelegationFake()
    with pytest.raises(ValueError, match=code):
        d2.run(delegation_plan, transport=fake)
    assert not fake.bodies


def test_recorded_failure_is_sent_again_with_earlier_codes(delegation_plan: Path) -> None:
    class Invalid:
        calls = 0

        def send(self, body: bytes) -> Response:
            self.calls += 1
            return Response(200, b'{"choices":[{"message":{"content":"{}"}}]}')

    invalid = Invalid()
    first = d2.run(delegation_plan, transport=invalid, max_workers=1)
    assert first["failed"] == 6 and invalid.calls == 36
    second = d2.run(delegation_plan, transport=invalid, max_workers=1)
    assert second["failed"] == 6 and invalid.calls == 72
    fake = DelegationFake()
    third = d2.run(delegation_plan, transport=fake, max_workers=1)
    assert third["done"] == 6 and len(fake.bodies) == 6
    for path in delegation_plan.glob("results/*/*.json"):
        value = d2.read_json(path)
        assert value["earlier_failed_tries"] == 2
        assert len(value["earlier_failure_codes"]) == 2
        assert all(code in {"invalid_answer", "invalid_response", "attempt_budget_exhausted"}
                   for code in value["earlier_failure_codes"])
    summary = dr.report(delegation_plan)["summary"]
    assert summary["failed_tries_per_arm"] == {"score-cut": 8, "library-cut": 4}
    assert summary["failed_tries_per_pass"] == {"A": 4, "B": 4, "library-cut": 4}
    assert summary["reply_count"] == 78
    assert not list(delegation_plan.glob("calls/*/*.failed-*/*/replay.json"))


def test_failure_after_three_runs_stays_recorded(delegation_plan: Path) -> None:
    class Invalid:
        def send(self, body: bytes) -> Response:
            return Response(200, b'{"choices":[{"message":{"content":"{}"}}]}')

    for _ in range(3):
        assert d2.run(delegation_plan, transport=Invalid(), max_workers=1)["failed"] == 6
    fake = DelegationFake()
    assert d2.run(delegation_plan, transport=fake, max_workers=1)["cached"] == 6
    assert not fake.bodies
    summary = dr.report(delegation_plan)["summary"]
    assert summary["failed_tries_per_arm"] == {"score-cut": 12, "library-cut": 6}
    assert summary["failed_tries_per_pass"] == {"A": 6, "B": 6, "library-cut": 6}
    assert summary["failed_passes"] == 6
    assert summary["primary_measure"]["decision"] == "incomplete"
    for path in delegation_plan.glob("results/*/*.json"):
        value = json.loads(path.read_text())
        assert value["cell"] is None and value["earlier_failed_tries"] == 2


def test_full_derivation_refusal_is_recorded_as_failure(
    delegation_plan: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = d2.derive_cell

    def refused(rubric: Any, *args: Any, **kwargs: Any) -> Any:
        if any(row["id"] == "del_5" for row in rubric.specification["items"]):
            raise ValueError("synthetic_full_derive_refusal")
        return original(rubric, *args, **kwargs)

    monkeypatch.setattr(d2, "derive_cell", refused)
    result = d2.run(delegation_plan, transport=DelegationFake(), max_workers=1)
    assert result["failed"] == 4 and result["done"] == 2
    summary = dr.report(delegation_plan)["summary"]
    assert summary["failure_codes"] == {"synthetic_full_derive_refusal": 4}
    assert summary["primary_measure"]["decision"] == "incomplete"


def test_failed_retry_does_not_replay_an_older_stopped_reply(
    delegation_plan: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    controls = []

    class Observed(RunControl):
        def __init__(self) -> None:
            super().__init__()
            controls.append(self)

    class Invalid:
        def send(self, body: bytes) -> Response:
            return Response(200, b'{"choices":[{"message":{"content":"{}"}}]}')

    class Stop(Invalid):
        def send(self, body: bytes) -> Response:
            controls[-1].stop("cancelled")
            return super().send(body)

    monkeypatch.setattr(d2, "RunControl", Observed)
    assert d2.run(delegation_plan, transport=Stop(), max_workers=1)["stopped"] == 1
    assert d2.run(delegation_plan, transport=Invalid(), max_workers=1)["failed"] == 6
    fake = DelegationFake()
    assert d2.run(delegation_plan, transport=fake, max_workers=1)["done"] == 6
    assert len(fake.bodies) == 6
    assert all(len(body["messages"]) == 1 for body in fake.bodies)
