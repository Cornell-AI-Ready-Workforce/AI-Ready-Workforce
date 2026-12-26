"""Offline persona checks. All workspace and judge replies are synthetic."""

import json
import socket
import subprocess
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from scripts.persona_run import command, driver, player, report
from persona_run_fixture import stored_exports, stub_runs, workspace_client


def test_unearnable_item_and_chances(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    items = ["blocked", "skipped", "absent", "unknown", "free", "once", "ordinary"]

    def stub_player(persona):
        return {item: "no" if item == "skipped" else "yes" for item in items}

    def stub_judge(persona):
        return {
            "blocked": "no", "skipped": "no", "absent": "not_applicable", "unknown": "cannot_assess",
            "free": "yes", "once": "not_applicable" if persona.style == "terse" else "yes", "ordinary": "yes",
        }

    rows = []
    for persona in report.PLAN:
        planned = set(items) if persona.skill == "strong" else {"ordinary"}
        rows.append(report.match(persona, 1, planned, stub_player(persona), stub_judge(persona)))
    result = report.receipt("abc", rows, [])
    report.write(bundle, result)
    saved = json.loads((tmp_path / "participant-check.json").read_text())
    assert not list(bundle.iterdir())
    assert saved["bundle_digest"] == "abc" and saved["checker_version"]
    assert saved["status"] == "findings"
    assert {(row["kind"], row["item_id"]) for row in saved["findings"]} == {
        ("item_never_earned", "blocked"), ("item_never_earned", "skipped"), ("item_earned_without_plan", "free"),
    }
    strong = next(row for row in saved["sessions"] if row["skill"] == "strong")
    assert strong["persona_skipped"] == ["skipped"]
    assert strong["judge_did_not_credit"] == ["blocked"]
    assert strong["excluded"] == {"absent": "not_applicable", "unknown": "cannot_assess", "once": "not_applicable"}
    assert saved["items"]["1"]["absent"]["strong_chances"] == 0


def test_dry_run_has_no_live_effects(monkeypatch, capsys):
    bundle = Path(__file__).resolve().parents[3] / "examples/assessments/mint-manifests/ai-fluency-recovery-day-v3"

    def unexpected(*args, **kwargs):
        raise AssertionError("live operation")

    monkeypatch.setattr(command, "run", unexpected)
    monkeypatch.setattr(report, "write", unexpected)
    monkeypatch.setattr(socket.socket, "connect", unexpected)
    monkeypatch.setattr(socket.socket, "connect_ex", unexpected)
    monkeypatch.setattr(subprocess, "run", unexpected)
    assert command.main([str(bundle), "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert len(plan["sessions_per_task"]) == 8
    assert plan["tasks"] == [1, 2]
    assert plan["item_count"] > 1
    assert len(plan["bundle_digest"]) == 64
    plans = {row["skill"]: set(row["planned_items"]) for row in plan["sessions_per_task"]}
    assert plans["weak"] < plans["average"] < plans["strong"]
    assert len(plans["strong"]) == plan["item_count"]
    assert command.main([str(bundle), "--dry-run", "--single"]) == 0
    assert json.loads(capsys.readouterr().out)["output"] == str(bundle.parent / "participant-check.single.json")


def test_unit_with_one_unearnable_step(client, admin_headers, monkeypatch, tmp_path):
    from scripts import generation_tooling, research_export_client, seed_qa_session

    sid, run, exports = stored_exports(client, admin_headers)
    versions = command.export_rows(exports["derived"], run, "derived", "scores")
    assert sorted(row["served"] for row in versions) == [False, True]
    aid, rev, job, message = [str(uuid4()) for _ in range(4)]
    task = player.Task(1, {"task": 1}, {"blocked": "synthetic"}, {"blocked": "hard"},
                       {"blocked": "description"}, {"binding_sha256": "a" * 64})
    bundle = tmp_path / "synthetic"
    bundle.mkdir()
    monkeypatch.setattr(command, "read_folder", lambda folder: {"scoring": {}})
    monkeypatch.setattr(command, "tasks", lambda unit: [task])
    monkeypatch.setattr(seed_qa_session, "load_local_runtime_env", lambda: None)
    monkeypatch.setattr(generation_tooling, "client_from_args", lambda args: SimpleNamespace(headers={}))
    seed = {"run_id": run, "url": "/assessment/start?token=synthetic", "session_id": sid}
    monkeypatch.setattr(seed_qa_session, "seed_qa_session", lambda args, progress: seed)
    monkeypatch.setattr(player.Player, "load", lambda *args: player.Player("stub", "", "", {"1": "fixture"}))
    source_id, saved_rev = str(uuid4()), str(uuid4())
    slot = {"key": "memo", "label": "Memo", "selected_artifact_id": "draft",
            "eligible_artifact_ids": ["draft", aid]}
    actions = iter([
        {"kind": "message", "text": "synthetic", "attachments": [source_id]},
        {"kind": "open", "artifact_id": aid},
        {"kind": "edit", "artifact_id": aid, "text": "new", "element_id": "p1", "expected_text": "old"},
        {"kind": "choose", "slot": "memo", "artifact_id": aid},
        {"kind": "choose", "slot": "memo", "artifact_id": aid},
        {"kind": "submit", "rating": 3},
    ])

    def stub_player(model, instructions, inputs):
        if "trace" in inputs:
            assert "planned" not in inputs and "persona" not in inputs
            assert "unplanned" not in inputs
            assert inputs["files"] == [
                {"artifact_id": aid, "title": "synthetic", "status": "output"},
                {"artifact_id": source_id, "title": "synthetic source", "status": "source"},
            ]
            trace = inputs["trace"]
            assert trace[1]["revision_id"] == rev
            assert trace[2]["content"] == "new" and trace[2]["revision_id"] == saved_rev
            assert trace[3]["changed"] is True and trace[4]["changed"] is False
            assert trace[-2] == {"kind": "submit", "rating": 3, "deliverables": [
                {"slot": "memo", "label": "Memo", "artifact_id": aid, "title": "synthetic"},
            ]}
            assert list(trace[-1]) == ["conversation"]
            return {"blocked": "yes"}
        assert inputs["planned"] == task.questions
        assert inputs["workspace"]["clock"] == {"state": "running", "remaining_seconds": 143}
        assert "facts" not in inputs
        assert inputs["workspace"]["deliverables"] == [slot]
        return next(actions)

    monkeypatch.setattr(player, "invoke", stub_player)
    client = workspace_client(sid, run, aid, rev, job, message, slot, source_id, saved_rev)
    monkeypatch.setattr(command.httpx, "Client", lambda **kwargs: client)
    monkeypatch.setattr(research_export_client, "download_research_export",
                        lambda url, kind, headers: SimpleNamespace(content=exports[kind]))
    assert command.main([str(bundle), "--single", "--base-url", "http://localhost", "--model", "stub"]) == 0
    assert client.is_closed
    raw = (tmp_path / "participant-check.single.json").read_text()
    assert "private-token" not in raw and "private@example.test" not in raw
    result = json.loads(raw)
    assert result["status"] == "findings"
    assert result["findings"] == [{"kind": "item_never_earned", "task": 1, "item_id": "blocked"}]
    row, = result["sessions"]
    assert "trace" not in row and "files" not in row and result["checker_version"] == "persona_run_v2"
    assert row["cards"] == [{"line": "synthetic card"}]
    assert row["chat"] == [{"role": "assistant", "text": "synthetic reply"}]
    assert row["judge_did_not_credit"] == ["blocked"]
    assert row["model_ids"] == ["test-model-served"] and row["cost_usd"] is None
    assert row["levels"] == {"description": 1}
    with pytest.raises(ValueError, match="wrong_export"):
        command.scores(exports["raw"], exports["derived"], run, [sid], [task])
    with pytest.raises(ValueError, match="unit_mismatch"):
        task.pins["binding_sha256"] = "other"
        command.scores(exports["derived"], exports["raw"], run, [sid], [task])


def test_failed_run_has_no_item_verdict():
    row = report.match(report.PLAN[0], 1, {"item"}, {"item": "yes"}, {"item": "no"})
    receipt = report.receipt("abc", [row], [{"step": "submit", "http_status": 409}])
    assert receipt["status"] == "failed"
    assert receipt["findings"] == [{"kind": "run_failure", "step": "submit", "http_status": 409}]


def test_no_chance_is_not_a_miss(monkeypatch, tmp_path, capsys):
    row = report.match(report.PLAN[0], 1, {"item"}, {"item": "no"}, {"item": "not_applicable"})
    receipt = report.receipt("abc", [row], [])
    assert receipt["status"] == "pass"
    assert receipt["items"]["1"]["item"]["outcome"] == "no_chance"
    assert not row["persona_skipped"]
    monkeypatch.setattr(command, "read_folder", lambda folder: {"scoring": {}})
    monkeypatch.setattr(command, "tasks", lambda unit: [SimpleNamespace(number=1)])
    monkeypatch.setattr(command, "run", lambda *args: receipt)
    bundle = tmp_path / "unit"
    bundle.mkdir()
    assert command.main([str(bundle), "--single", "--model", "stub", "--base-url", "http://localhost"]) == 0
    assert json.loads(capsys.readouterr().out)["no_chance"] == 1


def test_refuse_remote_origin_and_incomplete_checks():
    with pytest.raises(ValueError, match="loopback"):
        command.local_origin("http://localhost@example.test")
    with pytest.raises(ValueError, match="item_coverage"):
        report.match(report.PLAN[0], 1, {"item"}, {}, {"item": "no"})


def test_follow_up_keeps_first_run_and_excludes_stale_results(tmp_path):
    bundle = tmp_path / "scenario"
    bundle.mkdir()
    sessions = []
    for persona in report.PLAN:
        planned = {"item"} if persona.skill == "strong" else set()
        row = report.match(persona, 1, planned, {"item": "cannot_assess"}, {"item": "no"})
        sessions.append({**row, "player_model": "stub"})
    first = report.receipt("abc", sessions, [])
    assert first["items"]["1"]["item"]["unresolved"] == 4
    report.write(bundle, first)
    with pytest.raises(ValueError, match="no_matching_findings"):
        report.prior_sessions(bundle, "different", [1], "stub")
    rows = report.prior_sessions(bundle, "abc", [1], "stub")
    for persona in report.FOLLOW_UP:
        rows.append(report.match(persona, 1, {"item"}, {"item": "yes"}, {"item": "yes"}))
    follow_up = report.receipt("abc", rows, [])
    assert follow_up["status"] == "pass" and len(follow_up["sessions"]) == 10
    assert follow_up["items"]["1"]["item"]["strong_chances"] == 6


@pytest.mark.parametrize("selected", [None, "default"])
def test_ambiguous_submission_needs_a_choice(selected):
    api = driver.Driver(None)
    api.workspace = "/workspace"
    slot = {"key": "memo", "selected_artifact_id": selected, "eligible_artifact_ids": ["default", "new"]}
    api.request = lambda *args: {"deliverables": [slot]}
    with pytest.raises(ValueError, match="deliverable_selection_ambiguous"):
        api.submit(player.Submit(kind="submit", rating=3))


@pytest.mark.parametrize("failure", ["assistant_turn_failed", "edit_requires_open", "reflection_missing"])
def test_driver_refusals(failure, monkeypatch):
    aid, mid = str(uuid4()), str(uuid4())
    actions = iter([player.Open(kind="open", artifact_id=aid), player.Message(kind="message", text="test"),
                    player.Edit(kind="edit", artifact_id=aid, text="test"),
                    player.Edit(kind="edit", artifact_id=aid, text="test")])
    if failure == "reflection_missing":
        actions = iter([player.Submit(kind="submit", rating=3)] * 2)
    file = {"artifact_id": aid, "title": "fixture", "status": "active", "read_only": False, "format": "text"}
    outcome = "failed" if failure == "assistant_turn_failed" else "completed"
    replies = {
        "conversation": {"items": []}, "artifacts": {"items": [file]},
        "progress": {"deliverables": [], "timebox_state": "running", "timebox_remaining_seconds": 100},
        "open": {**file, "latest_revision": {"content": "sample", "revision_id": str(uuid4())}},
        "message": {"message_id": mid}, "assistant_turn": {},
        "turn_poll": {"items": [{"kind": "assistant_turn", "request_message_id": mid, "outcome": outcome}]},
    }
    api = driver.Driver(None)
    api.workspace = "/workspace"
    api.request = lambda step, *args: replies[step]
    actor = player.Player("stub", "", "", {"1": "fixture"})
    task = player.Task(1, {}, {}, {}, {}, {})
    monkeypatch.setattr(player, "invoke", lambda model, prompt, inputs: next(actions).model_dump())
    with pytest.raises((RuntimeError, ValueError), match=failure):
        api.play(actor, task, report.PLAN[0], True)


def test_option_only_question():
    question = {"allow_free_text": False, "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}]}
    conversation = {"items": [{"kind": "message", "message": {"message_id": "q", "metadata": {
        "interaction_type": "question", "question": question}}}]}
    answer = driver.message_payload(player.Message(kind="message", option_id="b"), conversation)
    assert answer["body"] == "B"
    assert answer["metadata"] == {"interaction_type": "question_answer", "question_message_id": "q",
                                  "selected_option_id": "b", "free_text": None}
    with pytest.raises(ValueError):
        driver.message_payload(player.Message(kind="message", text="other"), conversation)


def test_player_retries_once_and_keeps_effort_for_review(monkeypatch):
    replies = iter(["invalid", '{"kind":"submit","rating":3}', '{}', '{}', '{}'])

    def fake_cli(args, **kwargs):
        assert args[args.index("-c") + 1] == 'model_reasoning_effort="xhigh"'
        assert kwargs["timeout"] >= 1800
        Path(args[args.index("--output-last-message") + 1]).write_text(next(replies))

    monkeypatch.setattr(subprocess, "run", fake_cli)
    actor = player.Player("stub", "", "", {"1": "fixture"})
    task = player.Task(1, {}, {}, {}, {}, {})
    workspace = {"files": [], "reflection_required": False, "deliverables": [{"eligible_artifact_ids": ["file"]}]}
    assert actor.decide(task, report.PLAN[0], workspace, {}, {}).rating == 3
    assert actor.review(task, [], []) == {}
    with pytest.raises(ValueError):
        actor.decide(task, report.PLAN[0], workspace, {}, {})
    assert list(replies) == []
    assert report.receipt("abc", [], [])["reasoning_effort"] == {"player": "xhigh", "review": "xhigh"}


def test_resume_fleet_and_follow_up(monkeypatch, tmp_path):
    args, data, attempts = stub_runs(monkeypatch, tmp_path)

    def play(self, seed, actor, persona, tasks):
        if len(attempts) == 1:
            data["changed"] = True
        if len(attempts) == 10:
            raise RuntimeError("failed follow-up")
        return [{"session_id": seed["run_id"], "observed": {"item": "yes"}}]

    monkeypatch.setattr(driver.Driver, "session", play)
    result = tmp_path / "participant-check.json"
    assert command.main([*args, "--fleet"]) == 1
    assert len(attempts) == 1 and json.loads(result.read_text())["status"] == "failed"
    assert json.loads(result.read_text())["findings"][0]["error"] == "bundle_changed"
    del data["changed"]
    assert command.main([*args, "--fleet"]) == 0
    original = result.read_bytes()
    assert len(attempts) == 8 and json.loads(original)["sessions"][0]["session_id"] == attempts[0]
    assert command.main([*args, "--two-more"]) == 1
    assert result.read_bytes() == original
    failed = json.loads((tmp_path / "participant-check.follow-up.json").read_text())
    assert failed["status"] == "failed" and len(failed["sessions"]) == 9
    assert command.main([*args, "--two-more"]) == 0
    assert len(attempts) == 11
    assert [row["session_id"] for row in json.loads(result.read_text())["sessions"]] == attempts[:9] + attempts[10:]


def test_single_keeps_fleet_progress_and_failed_rerun_keeps_completed_fleet(monkeypatch, tmp_path):
    args, _, attempts = stub_runs(monkeypatch, tmp_path)

    def play(self, seed, actor, persona, tasks):
        if len(attempts) in (8, 12):
            raise RuntimeError("synthetic interruption")
        return [{"session_id": seed["run_id"], "observed": {"item": "yes"}}]

    monkeypatch.setattr(driver.Driver, "session", play)
    result = tmp_path / "participant-check.json"
    assert command.main([*args, "--fleet"]) == 1
    progress = result.read_bytes()
    assert len(json.loads(progress)["sessions"]) == 7
    assert command.main([*args, "--single"]) == 0
    assert result.read_bytes() == progress
    assert command.main([*args, "--fleet"]) == 0
    completed = result.read_bytes()
    assert len(attempts) == 10
    assert command.main([*args, "--fleet"]) == 1
    assert result.read_bytes() == completed
    assert len(report.prior_sessions(Path(args[0]), json.loads(completed)["bundle_digest"], [1], "stub")) == 8
    assert command.main([*args, "--fleet"]) == 0
    assert [row["session_id"] for row in json.loads(result.read_text())["sessions"]] == attempts[10:11] + attempts[12:]
    assert len(attempts) == 19
    assert command.main([*args, "--fleet"]) == 0
    assert len(attempts) == 27


def test_bundle_must_still_match_after_last_person(monkeypatch, tmp_path):
    args, data, attempts = stub_runs(monkeypatch, tmp_path)

    def play(self, seed, actor, persona, tasks):
        if persona == report.PLAN[-1]:
            data["changed"] = True
        return [{"session_id": seed["run_id"], "observed": {"item": "yes"}}]

    monkeypatch.setattr(driver.Driver, "session", play)
    assert command.main([*args, "--fleet"]) == 1
    failed = json.loads((tmp_path / "participant-check.json").read_text())
    assert len(attempts) == 8
    assert failed["findings"][0]["step"] == "bundle_check"
    assert failed["findings"][0]["error"] == "bundle_changed"


def test_new_eligible_file_requires_another_choice():
    api = driver.Driver(None)
    api.workspace = "/workspace"
    slot = {"key": "memo", "selected_artifact_id": "original", "eligible_artifact_ids": ["original", "other"]}
    api.choose(slot, "original")
    slot["eligible_artifact_ids"].append("new")
    api.request = lambda *args: {"deliverables": [slot]}
    with pytest.raises(driver.ActionError, match="deliverable_selection_ambiguous"):
        api.submit(player.Submit(kind="submit", rating=3))


@pytest.mark.parametrize("invalid", ["invalid", "[]", "{}", '{"key":"no","extra":"no"}', '{"key":"maybe"}',
                                     '{"key":[]}'])
def test_review_retries_invalid_reply_once(monkeypatch, invalid):
    actor = player.Player("stub", "", "", {})
    task = player.Task(1, {}, {"key": "fixture"}, {}, {}, {})
    replies = iter([invalid, '{"key":"cannot_assess"}', invalid, invalid])

    def invoke(*args):
        return json.loads(next(replies))

    monkeypatch.setattr(player, "invoke", invoke)
    assert actor.review(task, [], []) == {"key": "cannot_assess"}
    with pytest.raises(ValueError):
        actor.review(task, [], [])
    assert list(replies) == []
