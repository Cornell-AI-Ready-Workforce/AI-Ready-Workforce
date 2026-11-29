"""D2 request selection, durable resume and reply diagnostics on synthetic sessions."""

import base64
import importlib
import json
import stat
import sys
from pathlib import Path
from typing import Any

import pytest
from local_run_fixture import make_world
from test_engine_packet import A1, A2
from test_engine_score import answers

from aiw_scoring.engine_api import Response
from aiw_scoring.library_selection import library_choice

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
d2 = importlib.import_module("d2_local")
dr = importlib.import_module("d2_report")


class Fake:
    def __init__(self, *, inject: bool = False) -> None:
        self.bodies: list[dict[str, Any]] = []
        self.inject = inject

    def send(self, body: bytes) -> Response:
        request = json.loads(body)
        assert request["response_format"]["json_schema"]["name"] == "description_steps"
        self.bodies.append(request)
        schema = request["response_format"]["json_schema"]["schema"]
        value = answers()["description"]
        value = {key: item for key, item in value.items() if key in schema["properties"]}
        if self.inject and "des_new_content" not in schema["properties"]:
            self.inject = False
            value["des_new_content"] = ["Description item 3; item 11"]
            value["cannot_assess_items"] = [{"item": "des_11", "reason": "absent_record"}]
        envelope = {
            "model": "synthetic-argon",
            "choices": [{"message": {"content": json.dumps(value)}}],
        }
        return Response(200, json.dumps(envelope).encode(), {"x-litellm-call-id": "synthetic"})


@pytest.fixture
def planned(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    _, snapshot = make_world(tmp_path, monkeypatch)
    out = tmp_path / "comparison"
    summary = d2.plan(snapshot, out, people=1)
    assert summary["chosen_sessions"] == 2
    return out


@pytest.mark.parametrize("option", ["argument", "environment"])
def test_plan_cli_uses_configured_snapshot(tmp_path, monkeypatch, capsys, option):
    _, snapshot = make_world(tmp_path, monkeypatch)
    out = tmp_path / "comparison"
    args = ["d2_local", "plan", "--out", str(out), "--people", "1"]
    if option == "argument":
        args += ["--snapshot", str(snapshot)]
        monkeypatch.setenv("AIW_D2_SNAPSHOT", str(tmp_path / "unused"))
    else:
        monkeypatch.setenv("AIW_D2_SNAPSHOT", str(snapshot))
    monkeypatch.setattr(sys, "argv", args)

    assert d2.main() == 0
    assert json.loads(capsys.readouterr().out)["chosen_sessions"] == 2
    assert d2.load_manifest(out)["chosen"] == [A1, A2]


@pytest.mark.parametrize("setting", [None, ""])
def test_plan_cli_reports_missing_snapshot(tmp_path, monkeypatch, capsys, setting):
    if setting is None:
        monkeypatch.delenv("AIW_D2_SNAPSHOT", raising=False)
    else:
        monkeypatch.setenv("AIW_D2_SNAPSHOT", setting)
    out = tmp_path / "comparison"
    monkeypatch.setattr(sys, "argv", ["d2_local", "plan", "--out", str(out)])

    with pytest.raises(SystemExit) as error:
        d2.main()

    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "--snapshot" in message and "AIW_D2_SNAPSHOT" in message
    assert not out.exists()


def test_fixture_comparison_and_zero_send_resume(
    planned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = d2.load_manifest(planned)
    assert set(manifest["sessions"]) == {A1, A2}
    score_cut = json.loads(manifest["units"]["score-cut"]["files"][d2.RUBRIC])
    assert score_cut["exclude_items"] == ["des_11", "des_3"] and "library" not in score_cut
    library = d2.compile_unit(**manifest["units"]["library-cut"])
    facts = manifest["sessions"][A1]["inputs"]["arms"]["library-cut"]["facts"]
    expected_path = Path(__file__).parent / "fixtures/library_cut_description.txt"
    assert (
        d2.generate_prompts(library.rubric, facts).instructions["description"]
        == expected_path.read_bytes()
    )
    for session in manifest["sessions"].values():
        hashes = session["hashes"]
        assert hashes["score-cut"]["description"] != hashes["library-cut"]["description"]
        for dimension in d2.SKIPPED:
            assert hashes["score-cut"][dimension] == hashes["library-cut"][dimension]
    fake = Fake()
    assert d2.run(planned, transport=fake, max_workers=1)["finished"] == 6
    assert len(fake.bodies) == 6
    assert d2.run(planned, transport=fake, max_workers=1)["cached"] == 6
    assert len(fake.bodies) == 6
    result = dr.report(planned)
    for row in result["comparisons"]:
        assert row["compared"] == row["agree"] == 2
        assert row["item"] not in {"des_3", "des_11"}
    assert result["summary"]["reply_count"] == 6
    assert all(row["served_model"] == "synthetic-argon" for row in dr.call_receipts(planned))
    for path in planned.rglob("*"):
        expected = 0o700 if path.is_dir() else 0o600
        assert stat.S_IMODE(path.stat().st_mode) == expected
    progress = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert len(progress) == 6
    assert all(set(row) == {"done", "failed", "stopped", "pending"} for row in progress)
    hashes = {row["hashes"][arm]["description"]
              for row in manifest["sessions"].values() for arm in d2.ARMS}
    assert all(d2.request_hashes(body) in hashes for body in fake.bodies)
    assert all(body["model"] == d2.MODEL and body["reasoning_effort"] == "high"
               for body in fake.bodies)
    print("PROOF skipped_dimensions=3 equal_session_dimensions=6 non_description_sends=0")
    print("PROOF fake_A_B_agreement=100% finished_calls=6 resume_new_sends=0")


def test_rejected_replies_are_scanned(planned: Path) -> None:
    fake = Fake(inject=True)
    d2.run(planned, transport=fake, max_workers=1)
    result = dr.report(planned)
    flagged = [
        row for row in result["scan"]
        if row["content_removed_fields"] and row["pass"] == "library-cut"
    ]
    assert len(flagged) == 1
    assert flagged[0]["content_removed_cannot_assess"] == 1
    assert flagged[0]["content_explicit_references"] >= 1
    assert flagged[0]["content_ambiguous_numbers"] >= 1
    assert result["summary"]["reply_count"] == 7
    assert result["summary"]["failed_passes"] == 0
    print("PROOF rejected_reply_preserved=1 removed_field_flagged=1 item_reference_flagged=1")


@pytest.mark.parametrize("dimension,field", [
    ("delegation", "messages"), ("delegation", "response_format"),
    ("discernment", "messages"), ("diligence", "messages"),
])
def test_non_description_difference_refuses_session_before_send(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, dimension: str, field: str
) -> None:
    _, snapshot = make_world(tmp_path, monkeypatch)
    original = d2.build_request

    def changed(rubric: Any, dim: str, messages: list[dict], **kwargs: Any) -> dict:
        body = original(rubric, dim, messages, **kwargs)
        if dim == dimension and library_choice(rubric) and A1 in messages[0]["content"]:
            if field == "messages":
                body["messages"] = [*body["messages"], {"role": "user", "content": str(A1)}]
            else:
                body["response_format"]["json_schema"]["strict"] = False
        return body

    monkeypatch.setattr(d2, "build_request", changed)
    out = tmp_path / "different"
    summary = d2.plan(snapshot, out, people=1)
    assert summary["refused_sessions"] == 1
    assert d2.load_manifest(out)["refused"][A1] == f"non_description_request_differs:{dimension}"
    fake = Fake()
    d2.run(out, transport=fake, max_workers=1)
    assert len(fake.bodies) == 3
    assert all(A1 not in row["messages"][0]["content"] for row in fake.bodies)
    print("PROOF differing_non_description_session_refused=1 refused_session_sends=0")


def test_completed_reply_replays_after_crash_before_result(
    planned: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = d2.derive_cell

    def interrupted(*args: Any, **kwargs: Any) -> Any:
        raise KeyboardInterrupt

    fake = Fake()
    monkeypatch.setattr(d2, "derive_cell", interrupted)
    with pytest.raises(KeyboardInterrupt):
        d2.run(planned, transport=fake, max_workers=1)
    assert len(fake.bodies) == 1
    monkeypatch.setattr(d2, "derive_cell", original)
    d2.run(planned, transport=fake, max_workers=1)
    assert len(fake.bodies) == 6
    assert dr.report(planned)["summary"]["reply_count"] == 6
    print("PROOF completed_reply_survives_crash=1 duplicate_sends=0")


def test_hash_tampering_and_unresolved_send_are_not_retried(planned: Path) -> None:
    manifest = d2.load_manifest(planned)
    sid = next(iter(manifest["sessions"]))
    manifest["sessions"][sid]["hashes"]["library-cut"]["delegation"] = "different"
    d2.write_json(planned / "manifest.json", manifest)
    fake = Fake()
    with pytest.raises(ValueError, match="request_hash_mismatch"):
        d2.run(planned, transport=fake, max_workers=1)
    assert not fake.bodies
    cache = d2.RecordedTransport(planned / "unresolved", fake)
    request = json.dumps({"metadata": {"nonce": "one"}}).encode()
    d2.write_json(
        cache.root / "1" / "reply.json", {"request_sha256": d2.request_hashes(json.loads(request))}
    )
    with pytest.raises(ValueError, match="unfinished_send"):
        cache.send(request)
    assert not fake.bodies


def test_locked_paths_and_repository_output_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="replay_unsafe_path"):
        d2.plan(tmp_path / "locked" / "snapshot", tmp_path / "out", people=1)
    with pytest.raises(ValueError, match="outside every git"):
        d2.plan(tmp_path, Path(__file__).parent / "output", people=1)


def test_engine_refusal_is_recorded_without_replacing_the_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, snapshot = make_world(tmp_path, monkeypatch)
    original = d2.plan_local

    def refused(root: Path, source: Path, sessions: list[str]) -> Any:
        if A1 in sessions:
            raise ValueError("synthetic_engine_refusal")
        return original(root, source, sessions)

    monkeypatch.setattr(d2, "plan_local", refused)
    out = tmp_path / "refused"
    summary = d2.plan(snapshot, out, people=1)
    assert summary["chosen_sessions"] == 2
    assert summary["refused_sessions"] == 1
    assert d2.load_manifest(out)["refused"][A1] == "synthetic_engine_refusal"
    assert set(d2.load_manifest(out)["sessions"]) == {A2}


@pytest.mark.parametrize("content", [None, '{"cannot_assess_items": 3}'])
def test_invalid_reply_shapes_remain_scannable(content: Any) -> None:
    raw = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
    row = {
        "session_id": A1,
        "pass": "library-cut",
        "attempt": 1,
        "reply": {"body": base64.b64encode(raw).decode()},
    }
    scan = dr.scan_reply(row, {"des_new_content", "des_steps"})
    assert scan["content_removed_cannot_assess"] == 0
