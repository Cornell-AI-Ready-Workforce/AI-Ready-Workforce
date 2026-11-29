"""L523 item 21 (des_off_topic, fault des_21) in draft 13, on synthetic answers only."""

import json
from copy import deepcopy

import pytest
from draft7_fixture import mark
from evidence_corpus import MISSING, finish
from item21_fixture import DRAFT13, ITEM_21, before_item_21, schema_before_item_21
from test_engine_draft13 import case_for

from aiw_scoring.engine_runner import DimensionRequest, validator
from aiw_scoring.evidence_context import chat_marker_acts
from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import SCHEMAS, load_rubric
from aiw_scoring.scoring import derive_score
from aiw_scoring.step_items_v6 import cited_ids
from aiw_scoring.step_join_v6 import derive_v6

FIELDS = ("faults", "gates", "item_statuses")


@pytest.fixture(scope="module")
def spec():
    return load_rubric(DRAFT13)


def prepared(value, marker=False, active=False, field="des_off_topic", item="des_21"):
    """A level 5 Description answer; ``field`` holds ``value`` and the other fault is empty."""
    case = case_for("description", 9, active)
    answer = case["answers"]["description"]
    answer.update(des_abusive=[], des_off_topic=[])
    answer[field] = value
    if marker:
        answer["cannot_assess_items"].append(mark(item, ref=MISSING))
    case = finish(case, "l523", (), active)
    if active:
        # The legacy fixture context predates mns_chat_acts; the engine context adds it (L521).
        case["context"]["mns_chat_acts"] = chat_marker_acts(case["packet"], case["facts"])
    return case


def scored(spec, case):
    answer, errors = validate_evidence(
        spec, "description", case["answers"]["description"], case["facts"], case["context"]
    )
    assert errors == []
    return derive_score(spec, "description", answer, case["facts"], case["context"])


def legacy_errors(spec, case):
    """The engine runner's legacy-format check on the draft 13 wire schema."""
    facts, context = case["facts"], case["context"]
    schema = generate_prompts(spec, facts).schemas["description"]
    request = DimensionRequest("description", "m", "high", facts, context, "draft_11")
    return validator(request, schema)(json.dumps(case["answers"]["description"]))[1]


def item_21(cell):
    return {field: cell[field]["des_21"] for field in FIELDS}


@pytest.mark.parametrize("active", [False, True])
def test_one_id_is_a_fault_that_blocks_level_5_and_adds_no_count(spec, active):
    found, clean = (scored(spec, prepared(value, active=active)) for value in (["M0"], []))
    assert item_21(found) == dict(
        faults=True, gates=dict(status="yes", acts=["M0"]), item_statuses="yes"
    )
    assert (found["level"], found["lower_bound"]) == (4, False)
    assert found["reasons"] == ["band", "des_21"]
    assert item_21(clean) == dict(
        faults=False, gates=dict(status="no", acts=[]), item_statuses="no"
    )
    assert (clean["level"], clean["lower_bound"], clean["reasons"]) == (5, False, ["band"])
    counts = ("yes", "medium_or_hard", "hard")
    assert [found[key] for key in counts] == [clean[key] for key in counts] == [9, 8, 4]
    assert "des_21" not in spec.tiers
    assert "des_21" in spec.inventory()["faults"]["description"]
    assert "des_21" not in spec.inventory(must_not_share=active)["scored"]["description"]


@pytest.mark.parametrize("active", [False, True])
def test_a_marker_with_an_empty_list_blocks_only_the_lower_level(spec, active):
    cell = scored(spec, prepared([], marker=True, active=active))
    assert item_21(cell) == dict(
        faults="cannot_assess",
        gates=dict(status="cannot_assess", acts=[]),
        item_statuses="cannot_assess",
    )
    # The lower level is blocked at 4; the upper level (5) is not, so lower_bound is true.
    assert (cell["level"], cell["lower_bound"]) == (4, True)
    assert cell["reasons"] == ["band", "fault_unknown"]


@pytest.mark.parametrize("value,marker", [(["M0"], False), ([], False), ([], True)])
def test_des_21_is_scored_like_des_15(spec, value, marker):
    off_topic = scored(spec, prepared(value, marker))
    abusive = scored(spec, prepared(value, marker, field="des_abusive", item="des_15"))
    for field in FIELDS:
        assert off_topic[field]["des_21"] == abusive[field]["des_15"]
    for key in ("level", "lower_bound", "yes", "medium_or_hard", "hard"):
        assert off_topic[key] == abusive[key]
    assert [r.replace("des_21", "des_15") for r in off_topic["reasons"]] == abusive["reasons"]


@pytest.mark.parametrize(
    "value,marker,error",
    [
        (["M99"], False, dict(field="des_off_topic", error="unknown_packet_id")),
        (["A0"], False, dict(field="des_off_topic.0", error="person_act_kind")),
        (["M0"], True, dict(field="cannot_assess_items.0", error="marker_on_passing_item")),
    ],
)
def test_bad_lists_are_validation_errors_on_both_paths(spec, value, marker, error):
    case = prepared(value, marker)
    _, errors = validate_evidence(
        spec, "description", case["answers"]["description"], case["facts"], case["context"]
    )
    assert errors == legacy_errors(spec, case) == [error]


@pytest.mark.parametrize("value,marker", [(["M0"], False), ([], False), ([], True)])
def test_the_legacy_sites_read_des_off_topic(spec, value, marker):
    case = prepared(value, marker)
    assert legacy_errors(spec, case) == []
    answer = deepcopy(case["answers"]["description"])
    legacy = derive_v6("description", answer, case["facts"], 2, case["context"], scorer="draft_11")
    assert item_21(legacy) == item_21(scored(spec, case))
    assert cited_ids(dict(des_off_topic=value)) == set(value)


@pytest.mark.parametrize("active", [False, True])
def test_rendered_prompt_is_draft_11_plus_the_three_inserts(spec, active):
    facts = case_for("diligence", active=active)["facts"]
    old = generate_prompts(load_rubric(SCHEMAS / "study1-draft11.json"), facts)
    new = generate_prompts(spec, facts)
    assert new.template == old.template
    for dim, raw in new.instructions.items():
        if dim != "description":
            assert raw == old.instructions[dim]
            assert json.dumps(new.schemas[dim]) == json.dumps(old.schemas[dim])
    text = new.instructions["description"]
    assert before_item_21(text) == old.instructions["description"] != text
    # Its own paragraph after the item 18 block, before the Flag section.
    assert text.index(ITEM_21) > text.index(b"\nItem 18. ")
    assert text.index(ITEM_21) + len(ITEM_21) == text.index(b"## Flag\n")
    schema = schema_before_item_21(new.schemas["description"])
    assert json.dumps(schema) == json.dumps(old.schemas["description"])
