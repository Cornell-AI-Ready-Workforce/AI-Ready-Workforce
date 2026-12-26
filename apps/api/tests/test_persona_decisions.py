"""Player input, local refusals and review evidence on synthetic workspaces."""

import json
from uuid import uuid4

import pytest

from scripts.persona_run import command, driver, player, report

OUTPUT = str(uuid4())
SOURCES = [str(uuid4()) for _ in range(51)]
SUBMIT = {"kind": "submit", "rating": 3}
MESSAGE = {"kind": "message", "text": "fixture"}
CHOOSE = {"kind": "choose", "slot": "slot", "artifact_id": OUTPUT}
EDIT = {"kind": "edit", "artifact_id": OUTPUT, "text": "replacement"}
OPEN = {"kind": "open", "artifact_id": OUTPUT}
TASK = player.Task(1, {}, {"one": "first", "two": "second", "three": "third"},
                   {"one": "easy", "two": "medium", "three": "hard"}, {}, {})
ACTOR = player.Player("stub", "", "", {"1": "fixture"})


@pytest.mark.parametrize("missing", [True, False], ids=["missing", "wrong_digest"])
def test_summary_failure_reaches_receipt_before_seeding(tmp_path, monkeypatch, capsys, missing):
    from scripts import seed_qa_session

    bundle = tmp_path / "bundle"
    bundle.mkdir()
    path = bundle.parent / "task-summary.json"
    data = {"scoring": {}}
    if not missing:
        path.write_text(json.dumps({"bundle_digest": "wrong", "tasks": {"1": "synthetic-private"}}))

    def unexpected(*args, **kwargs):
        pytest.fail("The runner touched the stack or model before checking the summary")

    monkeypatch.setattr(command, "read_folder", lambda folder: data)
    monkeypatch.setattr(command, "tasks", lambda unit: [TASK])
    monkeypatch.setattr(seed_qa_session, "load_local_runtime_env", unexpected)
    monkeypatch.setattr(player, "invoke", unexpected)
    assert command.main([str(bundle), "--single", "--base-url", "http://localhost", "--model", "stub"]) == 1
    receipt = (tmp_path / "participant-check.single.json").read_text()
    assert "synthetic-private" not in receipt
    failure, = json.loads(receipt)["findings"]
    assert failure["step"] == "author_files"
    assert failure["error"] == (f"task_summary_missing at {path.resolve()}" if missing else "summary_bundle_mismatch")
    assert json.loads(capsys.readouterr().out)["findings"] == [failure]


def test_each_bundle_loads_its_own_summary(tmp_path):
    for name in ("first", "second"):
        bundle = tmp_path / name / "bundle"
        bundle.mkdir(parents=True)
        summaries = {"1": name}
        (bundle.parent / "task-summary.json").write_text(json.dumps({"bundle_digest": name, "tasks": summaries}))
        assert player.load_summaries(bundle, name, [TASK]) == summaries


@pytest.mark.parametrize(("summary", "reason"), [
    ("{", "invalid_task_summary"),
    ('{"bundle_digest":"abc","tasks":[]}', "invalid_task_summary"),
    ('{"bundle_digest":"abc","tasks":{"2":"fixture"}}', "summary_bundle_mismatch"),
    ('{"bundle_digest":"abc","tasks":{"1":"   "}}', "empty_task_summary"),
    ('{"bundle_digest":"abc","tasks":{"1":"PLACEHOLDER"}}', "author_text_required"),
])
def test_summary_requires_complete_task_text(tmp_path, summary, reason):
    (tmp_path / "task-summary.json").write_text(summary)
    with pytest.raises(player.AuthorFileError, match=reason):
        player.load_summaries(tmp_path / "bundle", "abc", [TASK])


def card(key, allow_text=False):
    question = {"allow_free_text": allow_text, "options": [{"id": key, "label": key.upper()}]}
    return {"kind": "message", "message": {"message_id": key, "metadata": {
        "interaction_type": "question", "question": question,
    }}}


@pytest.fixture
def workspace(monkeypatch):
    api = driver.Driver(None)
    api.workspace = "/workspace"
    output = {"artifact_id": OUTPUT, "title": "result", "format": "output_html_v1", "status": "active",
              "read_only": False, "latest_revision": {"revision_id": str(uuid4()), "content": "before"}}
    sources = [{**output, "artifact_id": key, "title": key, "status": "source", "read_only": True}
               for key in SOURCES]
    slot = {"key": "slot", "label": "Result", "eligible_artifact_ids": [OUTPUT], "selected_artifact_id": None}
    progress = {"deliverables": [slot], "timebox_state": "running", "timebox_remaining_seconds": None}
    replies = {"conversation": {"items": []}, "artifacts": {"items": [output, *sources]}, "progress": progress}
    calls = []
    decisions = []
    actions = []

    def request(step, *args):
        calls.append(step)
        return replies[step]

    def invoke(model, prompt, inputs):
        decisions.append(inputs)
        return actions.pop(0)

    def play(*sequence, more=False):
        actions.extend(sequence)
        return api.play(ACTOR, TASK, report.Persona("average", "terse", 1), more)

    monkeypatch.setattr(player, "invoke", invoke)
    api.request = request
    return play, replies, calls, decisions


def test_plan_and_clock_are_current(workspace):
    play, replies, _, decisions = workspace
    play(SUBMIT)
    assert decisions[0]["planned"] == {"one": "first", "two": "second"}
    assert decisions[0]["unplanned"] == {"three": "third"}
    assert decisions[0]["workspace"]["clock"] == {"state": "running", "remaining_seconds": None}
    replies["progress"].update(timebox_state="paused", timebox_remaining_seconds=42)
    play(SUBMIT)
    assert decisions[1]["workspace"]["clock"] == {"state": "paused", "remaining_seconds": 42}


@pytest.mark.parametrize(("invalid", "code"), [
    ({**MESSAGE, "attachments": [OUTPUT]}, "attachment_not_source"),
    ({**MESSAGE, "attachments": ["absent"]}, "attachment_not_source"),
    ({**MESSAGE, "attachments": SOURCES}, "attachment_limit"),
    ({**MESSAGE, "attachments": [SOURCES[0], SOURCES[0]]}, "attachment_duplicate"),
    ({"kind": "message", "option_id": "secret"}, "question_missing"),
    ({**CHOOSE, "slot": "absent"}, "deliverable_unknown"),
    ({**CHOOSE, "artifact_id": SOURCES[0]}, "deliverable_not_eligible"),
    ({**OPEN, "artifact_id": "absent"}, "artifact_unknown"),
    ({**EDIT, "artifact_id": "absent"}, "artifact_unknown"),
    ({**EDIT, "artifact_id": SOURCES[0]}, "read_only_artifact"),
    (EDIT, "edit_requires_open"),
    ({**SUBMIT, "rating": "secret"}, "invalid_action"),
])
def test_refusal_before_any_action_request(workspace, invalid, code):
    play, _, calls, decisions = workspace
    play(invalid, SUBMIT)
    assert calls == ["conversation", "artifacts", "progress"]
    assert "refused" not in decisions[0]
    assert decisions[1] == {**decisions[0], "refused": code}


@pytest.mark.parametrize(("invalid", "code"), [
    (MESSAGE, "question_option_required"),
    ({"kind": "message", "option_id": "old"}, "question_option_unknown"),
])
def test_retry_uses_newest_unanswered_card(workspace, invalid, code):
    play, replies, _, decisions = workspace
    replies["conversation"]["items"] = [
        card("old", True), card("new"), card("done"),
        {"kind": "message", "message": {"metadata": {
            "interaction_type": "question_answer", "question_message_id": "done",
        }}},
    ]
    play(invalid, SUBMIT)
    assert decisions[1]["refused"] == code


@pytest.mark.parametrize(("format_id", "target"), [
    ("deck_html_v1", {"element_id": "p1"}),
    ("output_html_v1", {"expected_text": "before"}),
])
def test_edit_target_checked_after_open(workspace, format_id, target):
    play, replies, calls, decisions = workspace
    replies["open"] = replies["artifacts"]["items"][0]
    replies["open"]["format"] = format_id
    play(OPEN, {**EDIT, **target}, SUBMIT)
    assert decisions[-1]["refused"] == "missing_edit_target"
    assert "save" not in calls


def test_message_expires_open_inside_retry(workspace):
    play, replies, calls, decisions = workspace
    mid = str(uuid4())
    replies.update(open=replies["artifacts"]["items"][0], message={"message_id": mid}, assistant_turn={},
                   turn_poll={"items": [{"kind": "assistant_turn", "request_message_id": mid,
                                         "outcome": "completed"}]})
    play(OPEN, {**MESSAGE, "attachments": SOURCES[:50]}, EDIT, SUBMIT)
    assert decisions[-1]["refused"] == "edit_requires_open"
    assert "refused" not in decisions[1]
    assert calls.count("message") == 1 and "save" not in calls


@pytest.mark.parametrize(("eligible", "code"), [
    (None, "no_deliverables"),
    ([], "deliverable_missing"),
    ([OUTPUT], "deliverable_duplicate"),
    ([OUTPUT, "other"], "deliverable_selection_ambiguous"),
])
def test_second_submission_refusal_stops_without_writes(workspace, eligible, code):
    play, replies, calls, decisions = workspace
    slots = replies["progress"]["deliverables"]
    if eligible is None:
        slots.clear()
    else:
        slots.append({"key": "second", "eligible_artifact_ids": eligible, "selected_artifact_id": OUTPUT})
    with pytest.raises(driver.ActionError, match=code):
        play(SUBMIT, SUBMIT)
    assert len(decisions) == 2 and decisions[1]["refused"] == code
    assert calls == ["conversation", "artifacts", "progress"]


@pytest.mark.parametrize("field", ["did_well", "improve_next", None])
def test_required_reflection_checked_and_trimmed(workspace, field):
    play, _, calls, decisions = workspace
    reflection = {"did_well": "a" * 100, "improve_next": "b" * 2500}
    invalid = dict(SUBMIT)
    if field:
        invalid["reflection"] = {**reflection, field: " " + "x" * 99}
    valid = {**SUBMIT, "reflection": {key: " " + value + " " for key, value in reflection.items()}}
    decision = play(invalid, valid, more=True)[0]
    assert decisions[1]["refused"] == ("invalid_action" if field else "reflection_missing")
    assert decision.reflection.model_dump() == reflection
    assert calls == ["conversation", "artifacts", "progress"]


def test_corrected_pick_is_local_to_one_decision(workspace):
    play, replies, calls, decisions = workspace
    slot = replies["progress"]["deliverables"][0]
    slot.update(selected_artifact_id=OUTPUT, eligible_artifact_ids=[OUTPUT, "alternative"])
    decision, trace, _ = play(SUBMIT, CHOOSE, SUBMIT)
    assert decision.rating == 3
    assert decisions[1]["refused"] == "deliverable_selection_ambiguous"
    assert "refused" not in decisions[2]
    assert trace[0] == {**CHOOSE, "changed": False}
    assert len(trace) == 2
    assert calls == ["conversation", "artifacts", "progress", "artifacts", "progress"]


def test_submit_trace_includes_automatic_selection(monkeypatch):
    from persona_run_fixture import workspace_client

    sid, run, rev, job, message = [str(uuid4()) for _ in range(5)]
    slot = {"key": "memo", "label": "Memo", "selected_artifact_id": None, "eligible_artifact_ids": [OUTPUT]}
    seed = {"url": "/assessment/start?token=synthetic", "session_id": sid, "run_id": run}
    reviews = []

    def invoke(model, prompt, inputs):
        if "trace" in inputs:
            reviews.append(inputs)
            return {key: "no" for key in TASK.questions}
        return SUBMIT

    monkeypatch.setattr(player, "invoke", invoke)
    with workspace_client(sid, run, OUTPUT, rev, job, message, slot, SOURCES[0], str(uuid4())) as client:
        driver.Driver(client).session(seed, ACTOR, report.PLAN[0], [TASK])
    review, = reviews
    assert review["trace"] == [
        {"kind": "submit", "rating": 3, "deliverables": [
            {"slot": "memo", "label": "Memo", "artifact_id": OUTPUT, "title": "synthetic"},
        ]},
        {"conversation": []},
    ]
    assert review["files"][1] == {"artifact_id": SOURCES[0], "title": "synthetic source", "status": "source"}
