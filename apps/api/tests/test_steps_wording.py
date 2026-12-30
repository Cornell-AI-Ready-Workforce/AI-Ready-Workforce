"""The step wording of a session: the engine wording, plus a scenario unit's wording for its new items (L537)."""

import hashlib
import json
from importlib.resources import files
from itertools import combinations

import pytest
from aiw_scoring.binding_resolution import shipped_pins
from aiw_scoring.engine_api import compile_unit, step_questions, step_tiers

from app.schemas.score_protocols import StepsSessionRecord
from app.services import steps_chat
from app.services.job_errors import job_error_code
from app.services.steps_af_phrases import AF_PHRASES, NESTED_IN
from app.services.steps_binding import resolve_session_binding
from app.services.steps_feedback import af_steps, af_steps_line, steps_content
from app.services.steps_wording import StepsWording, steps_wording
from steps_unit import envelope
from test_score_protocols import dimension, record
from test_steps_feedback import scored

KEYS = ("delegation", "description", "discernment", "diligence")
STUDY1 = resolve_session_binding(envelope({"scoring_binding": shipped_pins("study1")})).rubric
# Test-only wording, absent from both live tasks.
WEAK, STRONG = "dil_vendor_check", "dil_vendor_all"
UNIT = {WEAK: {"question": "Checks the vendor list twice", "phrase": "checked the vendor list twice",
               "nested_in": STRONG},
        STRONG: {"question": "Checks every vendor list twice", "phrase": "checked every vendor list twice"}}
# sha256 of the af_steps rows and af_steps_line of every 1, 2 and 3 new study1 tiered steps, computed with the
# engine phrases before the wording overlay.
# Regenerate: print the digest in the test below; it also locks the engine questions, AF_PHRASES and NESTED_IN.
ENGINE_AF_SHA256 = "db7b1427e842ff455fd729e534f3297bf2dbf713c2fd16ed8394795cf12bb49b"


def records(rubric, new):
    tiers = step_tiers(rubric)

    def one(value):
        rows: dict[str, dict[str, str]] = {key: {} for key in KEYS}
        for step in new:
            rows[tiers[step][0]][step] = value
        return StepsSessionRecord.model_validate(record(dimensions={key: dimension(item_statuses=rows[key])
                                                                    for key in KEYS}))

    return one("no"), one("yes")


def unit_rubric():
    """A unit derivation of draft 13 with WEAK (medium) and STRONG (hard), each a copy of dil_9."""
    package = files("aiw_scoring")

    def text(path):
        return package.joinpath(path).read_bytes().decode("utf-8")

    def sha(value):
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    tiers = json.loads(text("schemas/rubrics/study1-draft13-tiers.json"))
    tiers.update({WEAK: dict(tier="medium", guess=True), STRONG: dict(tier="hard", guess=True)})
    tiers_text = json.dumps(tiers)
    rubric = json.loads(text("schemas/rubrics/study1-draft13.json"))
    dil_9 = next(row for row in rubric["items"] if row["id"] == "dil_9")
    rubric["items"] += [dict(dil_9, id=WEAK), dict(dil_9, id=STRONG)]
    rubric.update(scenario_id="unit_demo", revision="unit_demo_1",
                  tiers=dict(file="scenario/tiers.json", block="document", sha256=sha(tiers_text)))
    binding = json.loads(text("schemas/rubrics/study1-binding.json"))
    binding.update(scenario_id="unit_demo", rubric_revision="unit_demo_1",
                   tier_source=dict(scenario_id="unit_demo", revision="unit_demo_1", sha256=sha(tiers_text)))
    sheets = {}
    for row in binding["facts"]:
        sheets[f"scenario/facts-task{row['task']}.json"] = text(f"rating/facts-sheet-v1-task{row['task']}.json")
        row["approved"]["file"] = f"scenario/facts-task{row['task']}.json"
    unit = {"scenario/rubric.json": json.dumps(rubric), "scenario/binding.json": json.dumps(binding),
            "scenario/tiers.json": tiers_text, **sheets}
    return compile_unit(unit, "scenario/rubric.json", "scenario/binding.json").rubric


def test_no_unit_wording_is_the_engine_wording():
    assert steps_wording(None, library_questions={}) == StepsWording(step_questions(), dict(AF_PHRASES), dict(NESTED_IN))


def test_no_unit_wording_keeps_every_af_card_byte_identical():
    engine, rows = steps_wording(None, library_questions={}), []
    for size in (1, 2, 3):
        for new in combinations(step_tiers(STUDY1), size):
            steps = af_steps(*records(STUDY1, new), STUDY1, engine)
            rows.append([list(new), steps, af_steps_line(steps, engine)])
    assert len(rows) == 4525
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    assert digest == ENGINE_AF_SHA256


def test_unit_wording_adds_each_new_item_to_the_engine_wording():
    merged, engine = steps_wording(UNIT, library_questions={}), steps_wording(None, library_questions={})
    assert merged.questions == {**engine.questions, WEAK: UNIT[WEAK]["question"], STRONG: UNIT[STRONG]["question"]}
    assert merged.phrases == {**engine.phrases, WEAK: UNIT[WEAK]["phrase"], STRONG: UNIT[STRONG]["phrase"]}
    assert merged.nested_in == {**engine.nested_in, WEAK: STRONG}


@pytest.mark.parametrize("step", ["dil_9", "des_15", "dis_9"])
def test_unit_wording_never_overrides_an_engine_id(step):
    # dil_9 has a question and a phrase, des_15 only a question, dis_9 also nests in dis_10.
    with pytest.raises(ValueError, match=f"^steps_wording_engine_override:{step}$"):
        steps_wording({**UNIT, step: UNIT[STRONG]}, library_questions={})


@pytest.mark.parametrize("row", [
    {"question": "Checks the vendor list twice"},
    {**UNIT[STRONG], "tier": "hard"},
    {**UNIT[STRONG], "question": " "},
    {**UNIT[STRONG], "nested_in": None},
    {**UNIT[STRONG], "nested_in": STRONG},
    "checked the vendor list twice",
])
def test_unit_wording_refuses_an_entry_it_cannot_merge(row):
    with pytest.raises(ValueError, match=f"^steps_wording_invalid:{STRONG}$"):
        steps_wording({WEAK: UNIT[WEAK], STRONG: row}, library_questions={})


def test_unit_wording_refuses_a_wording_that_is_not_a_mapping():
    with pytest.raises(ValueError, match="^steps_wording_invalid$"):
        steps_wording([UNIT], library_questions={})  # type: ignore[arg-type]  # Exercise malformed input.


@pytest.mark.parametrize(("unit", "code"), [
    ([UNIT], "steps_wording_invalid"), ({STRONG: "phrase"}, "steps_wording_invalid"),
    ({"dil_9": UNIT[STRONG]}, "steps_wording_engine_override"),
])
def test_a_score_job_keeps_each_wording_refusal_code(unit, code):
    with pytest.raises(ValueError) as raised:
        steps_wording(unit, library_questions={})
    assert job_error_code(raised.value) == code


@pytest.mark.parametrize(("new", "shown"), [
    ((WEAK, STRONG), [STRONG]), ((WEAK,), [WEAK]), ((WEAK, STRONG, "dil_9"), ["dil_9", STRONG]),
    ((WEAK, STRONG, "dil_6", "dil_7"), [STRONG, "dil_7"]),
])
def test_a_new_unit_pair_names_only_the_stronger_step(new, shown):
    # study1 tiers: dil_6, dil_7 easy, dil_9 hard. The two unit items follow dil_9 in rubric order.
    rubric, wording = unit_rubric(), steps_wording(UNIT, library_questions={})
    steps = af_steps(*records(rubric, new), rubric, wording)
    assert steps == [{"step_id": step, "name": wording.questions[step]} for step in shown]
    if new == (WEAK, STRONG):
        line = "In this task you checked every vendor list twice. In Task 1 you did not."
        assert af_steps_line(steps, wording) == line
        # Without the unit nesting, the weaker step shows too.
        plain = StepsWording(wording.questions, wording.phrases, dict(NESTED_IN))
        assert [step["step_id"] for step in af_steps(*records(rubric, new), rubric, plain)] == [STRONG, WEAK]


def test_the_task2_card_and_the_chat_name_unit_steps_by_the_unit_wording():
    rubric, wording = unit_rubric(), steps_wording(UNIT, library_questions={})
    prior, now = records(rubric, (STRONG,))
    content = steps_content(scored(3, 3, 3, 3).model_copy(update={"session_record": now}), None, task=2, prior=prior,
                            rubric=rubric, feedback_condition="ai_feedback", improvement_bonus=True,
                            task1_only=False, wording=wording)
    card = content["debrief"]["adaptive_flexibility_v3"]
    assert card["steps"] == [{"step_id": STRONG, "name": UNIT[STRONG]["question"]}]
    assert card["steps_line"] == "In this task you checked every vendor list twice. In Task 1 you did not."
    cards = {"diligence": {"did_well": [dict(line_id=STRONG, quote="Check it twice.", line="L")], "improve": []}}
    assert steps_chat._card_moves(cards, wording.questions)[0]["rule"] == UNIT[STRONG]["question"]
    with pytest.raises(ValueError, match="^feedback_chat_steps_question_missing$"):
        steps_chat._card_moves(cards, steps_wording(None, library_questions={}).questions)
