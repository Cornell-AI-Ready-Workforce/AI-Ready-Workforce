"""A steps_v1 session with a scoring unit scores on its unit through the live score job (L536, L537).

Its rubric, pins and label come from the unit; its cards, Task 2 AF card and chat take the unit wording.
Synthetic data only, against the fake gateways of test_steps_score_job.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from aiw_scoring.engine_api import step_questions, unit_pins, version_pins
from aiw_scoring.engine_runner import Response

from app.db.session import SessionLocal
from app.models.sessions import SessionModel
from app.repositories.runtime import scoring_repository, session_repository
from app.services import feedback_chat, score_job, steps_binding, steps_scoring
from app.services.assessment_bonus import STEPS_KEYS
from app.services.job_errors import job_error_code
from app.services.score_run import get_current_score_run
from app.services.steps_af_phrases import AF_PHRASES
from app.services.steps_feedback import TWO_STEPS
from app.services.steps_wording import steps_wording
from scripts.build_recovery_day_unit import recovery_day_unit
from steps_unit import LABEL, STRONG, WEAK, WORDING, compiled, demo_unit, reference, with_sha
from test_aiw_scoring_package import StubTransport
from test_score_results_columns import running_job
from test_steps_score_job import FLOW, _calls, _served, card_answer, steps  # noqa: F401


def named_check(body):
    """The stub judge, plus the person's report on the first message of a check of the date against a source.

    dil_1 and dil_9 then say yes, and so do the unit's two copies of dil_9.
    """
    reply, request = StubTransport().send(body), json.loads(body)
    if "dil_named_checks" not in request["response_format"]["json_schema"]["schema"]["properties"]:
        return reply
    task = 1 if "| Task | 1 |" in request["messages"][-1]["content"] else 2
    answer = json.loads(json.loads(reply.body)["choices"][0]["message"]["content"])
    answer["dil_named_checks"] = [dict(act="M1", kind="report", basis="people_and_availability_xlsx",
                                       items=[dict(item=f"t{task}_date_date", reported_by=None, closed_by="open")])]
    return Response(200, json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode())


def card_data(body):
    user = json.loads(body)["messages"][1]["content"]
    return json.loads(user.split("\n## Evidence\n", 1)[1].rsplit("\n## Task\n", 1)[0])


def _score(session_id):
    score_job._handle_score_session(running_job(session_repository.get_session(session_id)))
    return scoring_repository.get_report(session_id).score_result


def test_a_unit_session_scores_on_its_unit_and_its_cards_and_chat_take_the_unit_wording(steps):  # noqa: F811
    unit, sent = demo_unit(), []
    steps.answers["steps_judge"] = named_check
    steps.answers["steps_cards"] = lambda body: sent.append(card_data(body)) or card_answer(body)
    pair = steps("ai_feedback_chat", unit, reference(unit))
    # A launch writes attempt_index into the policy; the fixture builds the session directly.
    session = session_repository.get_session(pair["t1"])
    session_repository.save_session(session.model_copy(update={"policy": {**session.policy, "attempt_index": 1}}))
    score = _score(pair["t1"])
    record, current = score.session_record, get_current_score_run(tenant_id="tenant_a", session_id=str(pair["t1"]))
    assert current["rubric_version"] == score.rubric_version == record.version_label == LABEL
    assert {row.rubric_version for row in _calls(pair["t1"])} == {LABEL}
    pins = unit_pins(compiled(unit))
    assert record.pins.model_dump(include=set(pins)) == pins
    assert pins["rubric_sha256"] != version_pins()["rubric_sha256"]
    statuses = record.dimensions["diligence"].item_statuses
    assert [statuses[step] for step in ("dil_1", "dil_9", WEAK, STRONG)] == ["yes"] * 4
    # Cards: card writer B gets the unit question of each unit step and writes a line on the stronger one.
    [data] = [row for row in sent if row.get("dimension") == "diligence"]
    questions = {row["step_id"]: row["question"] for row in data["steps"]}
    assert (questions[WEAK], questions[STRONG]) == (WORDING[WEAK]["question"], WORDING[STRONG]["question"])
    # The same single act earns dil_1 and dil_9. The stronger check leaves room for the next unit step.
    assert questions["dil_9"] == step_questions()["dil_9"] and data["did_well_steps"] == ["dil_9", STRONG, WEAK]
    review, = [row for row in sent if "cards" in row]
    draft, = [card for card in review["cards"] if card["dimension"] == "diligence"]
    assert [line["step_id"] for line in draft["did_well"]] == data["did_well_steps"]
    served = _served(pair["t1"])
    debrief = served[1]["debrief"]
    [section] = [row for row in debrief["fluency_sections"] if row["key"] == "diligence"]
    assert debrief["card_check"] == {"status": "ok"}
    assert [line["line_id"] for line in section["did_well"]] == ["dil_9", STRONG, WEAK]
    # Chat: the move of the unit step takes the unit question as its rule.
    moves = {move["move_id"]: move for move in
             feedback_chat._session_record(pair["t1"], tenant_id="tenant_a", served=served)["feedback_bundle"]["moves"]}
    assert (moves[STRONG]["rule"], moves[STRONG]["made"]) == (WORDING[STRONG]["question"], True)
    assert moves["dil_9"]["rule"] == step_questions()["dil_9"]


def test_a_unit_task2_af_card_names_a_new_unit_step_with_the_unit_wording(steps):  # noqa: F811
    unit = demo_unit()
    pair = steps("ai_feedback", unit, reference(unit))
    task1 = _score(pair["t1"])
    assert {task1.session_record.dimensions["diligence"].item_statuses[step] for step in ("dil_9", WEAK, STRONG)} == {"no"}
    steps.answers["steps_judge"] = named_check
    _score(pair["t2"])
    card = _served(pair["t2"])[1]["debrief"]["adaptive_flexibility_v3"]
    # dil_1 nests in dil_9 and WEAK in STRONG (L534), so only the stronger step of each pair shows.
    assert card["steps"] == [{"step_id": "dil_9", "name": step_questions()["dil_9"]},
                             {"step_id": STRONG, "name": WORDING[STRONG]["question"]}]
    assert card["steps_line"] == TWO_STEPS.format(AF_PHRASES["dil_9"], WORDING[STRONG]["phrase"])


def test_the_recovery_day_unit_scores_as_the_package_binding_does(steps):  # noqa: F811
    unit = with_sha(recovery_day_unit("recovery_day_v1"))
    package, from_unit = steps(), steps("ai_feedback", unit, reference(unit))
    records = [_score(pair["t1"]).session_record for pair in (package, from_unit)]
    assert records[0].version_label == records[1].version_label == "recovery_day_v1"
    assert records[0].pins == records[1].pins and records[0].pins.model_dump(include=set(version_pins())) == version_pins()
    assert records[0].dimensions == records[1].dimensions


def test_a_task2_on_the_recovery_day_unit_reads_its_task1_without_a_unit(steps, monkeypatch):  # noqa: F811
    # Recovery Day family: a Task 1 launched before the unit one-shot froze no unit; its Task 2, launched after it,
    # froze the Recovery Day unit. The one-shot changes only scoring_config, so both keep one flow_config.
    unit, pair = with_sha(recovery_day_unit("recovery_day_v1")), steps()
    assert reference(unit) == FLOW["scoring_binding"]
    with SessionLocal.begin() as db:
        row = db.get(SessionModel, str(pair["t2"]))
        row.instrument_snapshot = {**row.instrument_snapshot, "scoring_unit": unit}
    # steps_binding caches each unit it compiles: only Task 2 reaches the unit path.
    monkeypatch.setattr(steps_binding, "_UNITS", {})
    task1 = _score(pair["t1"]).session_record
    assert steps_binding._UNITS == {}
    # named_check answers both tasks alike, so only Task 2 gets it: the two tasks then differ in level.
    steps.answers["steps_judge"] = named_check
    task2 = _score(pair["t2"]).session_record
    assert list(steps_binding._UNITS) == [unit["unit_sha256"]]
    assert task1.version_label == task2.version_label == "recovery_day_v1"
    levels = [{key: record.dimensions[key].level for key in STEPS_KEYS} for record in (task1, task2)]
    assert levels[0] != levels[1], levels
    sections = _served(pair["t2"])[1]["debrief"]["fluency_sections"]
    assert [row["prior_attempt_score"] for row in sections] == [task1.dimensions[key].level / 5 for key in STEPS_KEYS]


@pytest.mark.parametrize(("make", "code"), [
    (lambda: demo_unit(wording=False), f"steps_wording_missing:{WEAK}"),
    (lambda: demo_unit(label="recovery_day_v1"), "steps_version_pins_mismatch"),
    (lambda: demo_unit(label="recovery_day_v2"), "steps_version_pins_mismatch"),
])
def test_a_unit_the_live_path_cannot_serve_is_refused_before_any_call(steps, make, code):  # noqa: F811
    unit = make()
    pair = steps("ai_feedback", unit, reference(unit))
    with pytest.raises(ValueError) as raised:
        _score(pair["t1"])
    assert str(raised.value) == code and job_error_code(raised.value) == code.partition(":")[0]
    assert _calls(pair["t1"]) == []


def test_a_draft13_step_without_a_phrase_is_refused_before_any_call(steps, monkeypatch):  # noqa: F811
    def without_dil_9(unit_wording, *, library_questions, library_phrases):
        wording = steps_wording(unit_wording, library_questions=library_questions, library_phrases=library_phrases)
        return replace(wording, phrases={key: value for key, value in wording.phrases.items() if key != "dil_9"})

    monkeypatch.setattr(steps_scoring, "steps_wording", without_dil_9)
    unit = demo_unit()
    pair = steps("ai_feedback", unit, reference(unit))
    with pytest.raises(ValueError, match="^steps_wording_missing:dil_9$"):
        _score(pair["t1"])
    assert _calls(pair["t1"]) == []



def test_v2_session_scores_with_its_frozen_pins(steps):  # noqa: F811
    unit = with_sha(recovery_day_unit("recovery_day_v2"))
    pair = steps("ai_feedback", unit, reference(unit))
    record = _score(pair["t1"]).session_record
    assert record.version_label == "recovery_day_v2"
    assert record.pins.model_dump(include=set(version_pins())) == unit_pins(compiled(unit))



def test_v1_pin_guard_computes_pins_once(monkeypatch):
    import importlib

    module = importlib.import_module("aiw_scoring.version_pins")
    expected, calls = version_pins(), []
    load = steps_binding.RECOVERY_DAY_PINS["recovery_day_v1"]
    clear = getattr(load, "cache_clear", lambda: None)
    clear()

    def measured(resolved):
        calls.append(resolved)
        return expected

    monkeypatch.setattr(module, "unit_pins", measured)
    try:
        assert load() == load() == expected
        assert len(calls) == 1
    finally:
        clear()
