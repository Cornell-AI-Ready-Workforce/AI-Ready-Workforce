"""The AI Fluency Scorer report rules: L497 bonus, L500 Task-1-only, L505 change line and steps, L507 reminder, L508 overall."""

from types import SimpleNamespace

import pytest
from aiw_scoring.binding_resolution import SHIPPED, shipped_pins
from aiw_scoring.engine_api import step_questions, step_tiers

from app.schemas.contracts import AdaptiveFlexibilityV3, ScoreResult
from app.schemas.score_protocols import StepsSessionRecord, steps_scores
from app.services.assessment_bonus import bonus_reminder_variant, improvement_bonus_earned
from app.services.steps_feedback import (
    KEPT_TOP,
    NO_RISE,
    _sections,
    af_line,
    af_steps,
    af_steps_line,
    overall_out_of_5,
    reminder_variant,
    steps_content,
    steps_reflection_fields,
)
from app.services.steps_af_phrases import AF_PHRASES, NESTED_IN
from app.services.steps_binding import resolve_session_binding
from app.services.steps_wording import steps_wording
from steps_unit import envelope
from test_score_protocols import dimension, record, steps_result

KEYS = ("delegation", "description", "discernment", "diligence")
RUBRIC = resolve_session_binding(envelope({"scoring_binding": shipped_pins("study1")})).rubric
ENGINE = steps_wording(None)


def scored(*levels, statuses=None):
    session_record = record(dimensions={key: dimension(level=level, yes=0, medium_or_hard=0, hard=0,
                                                       item_statuses=(statuses or {}).get(key, {"des_1": "yes"}))
                                        for key, level in zip(KEYS, levels)})
    scores, overall = steps_scores(StepsSessionRecord.model_validate(session_record))
    return ScoreResult.model_validate(steps_result(session_record=session_record, dimension_scores=scores,
                                                   overall_score=overall))


def test_sections_omit_retired_fields():
    sections = _sections(scored(4, 4, 4, 4), cards=None, prior=None, task=1)
    assert {section["key"] for section in sections} == set(KEYS)
    retired_fields = {"what_you_did_well", "ways_to_improve", "highlights"}
    for section in sections:
        assert not retired_fields.intersection(section)


@pytest.mark.parametrize(("levels", "shown"), [((3, 4, 2, 5), 4), ((1, 1, 1, 2), 1), ((2, 2, 3, 3), 3), ((5,) * 4, 5)])
def test_overall_is_the_mean_level_with_halves_rounded_up(levels, shown):
    assert overall_out_of_5(scored(*levels)) == shown


@pytest.mark.parametrize(
    ("prior", "now", "line"),
    [
        ((5,) * 4, (5,) * 4, KEPT_TOP),
        ((2, 3, 4, 5), (3, 3, 5, 5), "Your level rose in 2 of 4 dimensions since Task 1."),
        ((2, 3, 4, 5), (2, 3, 4, 5), NO_RISE),
        ((2, 3, 4, 5), (1, 3, 4, 4), NO_RISE),
    ],
)
def test_the_change_line_counts_the_dimensions_that_rose(prior, now, line):
    assert af_line(dict(zip(KEYS, prior)), dict(zip(KEYS, now))) == line


@pytest.mark.parametrize(
    ("first", "second", "earned"),
    [((2, 3, 4, 5), (2, 3, 4, 5), False), ((2, 3, 4, 5), (1, 3, 5, 5), False), ((2, 3, 4, 5), (2, 3, 5, 5), True),
     ((5,) * 4, (5,) * 4, True), ((5,) * 4, (4, 5, 5, 5), False)],
)
def test_the_bonus_follows_the_mean_level(first, second, earned):
    assert improvement_bonus_earned(scored(*first), scored(*second)) is earned


def test_the_task1_reminder_keeps_only_at_every_level_5():
    assert bonus_reminder_variant(scored(5, 5, 5, 5)) == "keep"
    assert bonus_reminder_variant(scored(5, 5, 5, 4)) == "improve"
    assert reminder_variant(scored(5, 5, 5, 5), improvement_bonus=True, task1_only=True) is None
    assert reminder_variant(scored(5, 5, 5, 5), improvement_bonus=False, task1_only=False) is None


def test_the_reflection_status_shows_the_overall_after_the_self_rating():
    session = SimpleNamespace(instrument_snapshot={"flow_config": {"scoring_binding": shipped_pins("study1")}})
    report = SimpleNamespace(score_result=scored(3, 4, 2, 5))
    fields = steps_reflection_fields(session, report, improvement_bonus=True, required=False)
    assert fields == {"scoring_protocol": "steps_v1", "bonus_reminder_variant": "improve", "overall_score_out_of_5": 4}
    fields = steps_reflection_fields(session, report, improvement_bonus=False, required=True)
    assert (fields["bonus_reminder_variant"], fields["overall_score_out_of_5"]) == (None, None)
    assert steps_reflection_fields(session, None, improvement_bonus=True, required=False)["overall_score_out_of_5"] is None


def test_task2_content_needs_the_task1_record_and_task1_refuses_one():
    options = dict(cards=None, rubric=RUBRIC, feedback_condition="ai_feedback", improvement_bonus=True, task1_only=False,
                   wording=ENGINE)
    with pytest.raises(ValueError, match="steps_prior_record_required"):
        steps_content(scored(1, 1, 1, 1), task=2, prior=None, **options)
    prior = scored(1, 1, 1, 1).session_record
    with pytest.raises(ValueError, match="steps_prior_record_required"):
        steps_content(scored(1, 1, 1, 1), task=1, prior=prior, **options)
    content = steps_content(scored(2, 1, 1, 1), task=2, prior=prior, **options)
    assert content["debrief"]["adaptive_flexibility_v3"]["af_line"] == "Your level rose in 1 of 4 dimensions since Task 1."
    assert content["debrief"]["card_check"] == {"status": "failed"} and content["debrief"]["bonus_reminder_variant"] is None
    assert content["text"].endswith("Adaptive Flexibility: Your level rose in 1 of 4 dimensions since Task 1.")
    assert content["debrief"]["adaptive_flexibility_v3"]["steps"] == []
    assert content["debrief"]["adaptive_flexibility_v3"]["steps_line"] is None


# Tiers in study1: des_1 easy, des_3 medium, dis_1 hard, dil_6 easy, dil_9 hard; rubric order des, dis_1, dil_6, dil_9.
TASK1 = dict(description={"des_1": "no", "des_2": "cannot_assess", "des_3": "no", "des_6": "yes"},
             discernment={"dis_1": "no"}, diligence={"dil_6": "no", "dil_9": "no", "dil_8": "no"}, delegation={"del_5": "no"})
TASK2 = dict(description={"des_1": "yes", "des_2": "yes", "des_3": "yes", "des_6": "yes"},
             discernment={"dis_1": "yes"}, diligence={"dil_6": "yes", "dil_9": "yes", "dil_8": "no"},
             delegation={"del_5": "not_assessed"})


@pytest.mark.parametrize(
    ("drop", "shown"),
    [((), ["dis_1", "dil_9"]), (("dis_1",), ["dil_9", "des_3"]), (("dis_1", "dil_9"), ["des_3", "des_1"]),
     (("dis_1", "dil_9", "des_3", "des_1", "dil_6"), [])],
)
def test_the_af_steps_are_no_to_yes_steps_hardest_first_by_rubric_tier(drop, shown):
    task2 = {dim: {step: "no" if step in drop else status for step, status in rows.items()} for dim, rows in TASK2.items()}
    steps = af_steps(scored(3, 3, 3, 3, statuses=TASK1).session_record, scored(3, 3, 3, 3, statuses=task2).session_record,
                     RUBRIC, ENGINE)
    assert steps == [{"step_id": step, "name": step_questions()[step]} for step in shown]


def test_the_task2_card_lists_its_steps_by_plain_name_with_every_change_line():
    options = dict(cards=None, rubric=RUBRIC, feedback_condition="ai_feedback", improvement_bonus=True, task1_only=False,
                   wording=ENGINE)
    names = [step_questions()[step] for step in ("dis_1", "dil_9")]
    steps_line = ("In this task you asked whether something the AI said was true or where it came from and checked a key"
                  " detail against a source. In Task 1 you did neither.")
    for prior, now, line in (((3,) * 4, (4, 3, 3, 3), "Your level rose in 1 of 4 dimensions since Task 1."),
                             ((3,) * 4, (3,) * 4, NO_RISE), ((5,) * 4, (5,) * 4, KEPT_TOP)):
        content = steps_content(scored(*now, statuses=TASK2), task=2, prior=scored(*prior, statuses=TASK1).session_record,
                                **options)
        card = AdaptiveFlexibilityV3.model_validate(content["debrief"]["adaptive_flexibility_v3"])
        assert card.af_line == line and [step.name for step in card.steps] == names and card.steps_line == steps_line
        assert content["text"].endswith("\n".join(["Adaptive Flexibility: " + line, steps_line]))


@pytest.mark.parametrize(
    ("steps", "line"),
    [([], None),
     (["dis_9"], "In this task you followed through on an issue you raised. In Task 1 you did not."),
     (["dis_9", "dil_9"], "In this task you followed through on an issue you raised and checked a key detail against a"
                          " source. In Task 1 you did neither.")],
)
def test_the_steps_line_names_zero_one_or_two_steps_in_the_persons_voice(steps, line):
    assert af_steps_line([{"step_id": step, "name": step_questions()[step]} for step in steps], ENGINE) == line


@pytest.mark.parametrize("binding_id", sorted(SHIPPED))
def test_every_tiered_step_of_a_shipped_binding_has_a_question_and_a_phrase(binding_id):
    rubric = resolve_session_binding(envelope({"scoring_binding": shipped_pins(binding_id)})).rubric
    tiered = set(step_tiers(rubric))
    assert tiered and tiered <= set(step_questions()) and tiered <= set(AF_PHRASES)
    assert set(NESTED_IN) | set(NESTED_IN.values()) <= tiered


# study1 tiers and rubric order: des_1 easy (first), dis_9 and dis_10 hard, dil_1 medium, dil_6 and dil_7 easy,
# dil_8 medium, dil_9 hard (last).
@pytest.mark.parametrize(
    ("new", "shown"),
    [(("dis_9", "dis_10"), ["dis_10"]), (("dis_9", "dis_10", "dil_9"), ["dis_10", "dil_9"]),
     (("dil_6", "dil_7"), ["dil_7"]), (("dil_6", "dil_7", "des_1"), ["des_1", "dil_7"]),
     (("dil_1", "dil_9"), ["dil_9"]), (("dil_1", "dil_9", "dil_8"), ["dil_9", "dil_8"]),
     (("dis_9", "dil_6", "dil_1"), ["dis_9", "dil_1"])],
)
def test_a_card_names_only_the_stronger_of_two_new_nested_steps(new, shown):
    tiers = step_tiers(RUBRIC)

    def statuses(value):
        rows: dict[str, dict[str, str]] = {}
        for step in new:
            rows.setdefault(tiers[step][0], {})[step] = value
        return rows

    steps = af_steps(scored(3, 3, 3, 3, statuses=statuses("no")).session_record,
                     scored(3, 3, 3, 3, statuses=statuses("yes")).session_record, RUBRIC, ENGINE)
    assert [step["step_id"] for step in steps] == shown


@pytest.mark.parametrize(
    ("card", "sent"),
    [({"steps": [], "steps_line": None}, {"steps": [], "steps_line": None}),
     ({"steps": [{"step_id": "dil_9", "name": "Q"}], "steps_line": "L"},
      {"steps": [{"step_id": "dil_9", "name": "Q"}], "steps_line": "L"})],
)
def test_a_steps_card_always_sends_steps_line(card, sent):
    base = dict(status="ready", af_line=NO_RISE, definition="D", subtitle="S")
    dumped = AdaptiveFlexibilityV3.model_validate({**base, **card}).model_dump(mode="json")
    assert {key: dumped[key] for key in ("steps", "steps_line") if key in dumped} == sent
