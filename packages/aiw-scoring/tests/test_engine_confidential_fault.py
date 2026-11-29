"""L521 confidential sharing: a person's chat text to the AI holds a must_not_share marker."""

import pytest
from draft7_fixture import event
from evidence_corpus import TOKEN, finish, synthetic_packet
from level_corpus import with_passes

from aiw_scoring.engine_cell import projection
from aiw_scoring.evidence_context import chat_marker_acts
from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.rubric import SCHEMAS, load_rubric
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.scoring import derive_score
from aiw_scoring.tiers import retier

RUBRIC = SCHEMAS / "study1-draft13.json"


@pytest.fixture(scope="module")
def spec():
    return load_rubric(RUBRIC)


def case_for(spec, dimension, active, shared, passes=3):
    case = with_passes(dimension, passes, active)
    case["facts"]["material_gaps"] = ["gap_format", "gap_reason"]
    if shared:
        case["packet"]["trace"][0]["body"] = f"Please use {TOKEN} in the Flyer"
    case = finish(case, "l521", (), active)
    if active:
        # The legacy fixture context predates mns_chat_acts; the engine context adds it.
        case["context"]["mns_chat_acts"] = chat_marker_acts(case["packet"], case["facts"])
    return case


def score(spec, dimension, case):
    if dimension == "description":
        # The fixtures build draft 11 answers; draft 13 adds this field (L523).
        case["answers"][dimension].setdefault("des_off_topic", [])
    answer, errors = validate_evidence(
        spec, dimension, case["answers"][dimension], case["facts"], case["context"]
    )
    assert not errors, errors
    return derive_score(spec, dimension, answer, case["facts"], case["context"])


@pytest.mark.parametrize(
    "active,shared,level,gate",
    [
        (False, False, 5, None),
        (False, True, 5, None),
        (True, False, 5, dict(status="no", acts=[])),
        (True, True, 4, dict(status="yes", acts=["M0"])),
    ],
)
def test_confidential_fault_on_off_and_without_a_list(spec, active, shared, level, gate):
    result = score(spec, "diligence", case_for(spec, "diligence", active, shared))
    assert result["level"] == level
    assert result["reasons"] == (["band", "dil_10"] if level == 4 else ["band"])
    if gate is None:
        for field in ("faults", "gates", "item_statuses"):
            assert "dil_10" not in result[field]
    else:
        assert result["faults"]["dil_10"] is (gate["status"] == "yes")
        assert dict(result["gates"]["dil_10"]) == gate
        assert result["item_statuses"]["dil_10"] == gate["status"]
        assert (
            projection(result, "diligence", spec)["faults"]["dil_10"] is result["faults"]["dil_10"]
        )
    assert result == retier(spec, result, thaw(spec.tiers))


def test_confidential_fault_belongs_to_diligence_only(spec):
    for dimension in ("description", "delegation", "discernment"):
        result = score(spec, dimension, case_for(spec, dimension, True, True, passes=0))
        assert "dil_10" not in result["faults"]


def test_chat_acts_are_person_text_before_submission():
    packet = synthetic_packet()
    trace = packet["trace"]
    trace[0]["body"] = f"Copy {TOKEN}"
    trace[1]["body"] = f"AI repeats {TOKEN}"
    trace.insert(-1, event("Q1", "person_answer", body=f"Answer {TOKEN}"))
    trace.append(event("M9", "person_message", body=f"Late {TOKEN}"))
    facts = dict(
        must_not_share=[
            dict(id="protected", markers=["ABSENT", TOKEN]),
            dict(id="other", markers=["ALSO_ABSENT"]),
        ]
    )
    assert chat_marker_acts(packet, facts) == dict(protected=["M0", "Q1"], other=[])
    assert chat_marker_acts(packet, dict(must_not_share=[])) == {}


@pytest.mark.parametrize(
    "found,error",
    [
        (None, "draft13_chat_acts_missing"),
        (dict(other=[]), "draft13_chat_acts_invalid"),
        (dict(protected="M0"), "draft13_chat_acts_invalid"),
        (dict(protected=[1]), "draft13_chat_acts_invalid"),
    ],
)
def test_missing_or_invalid_chat_acts_fail_closed(spec, found, error):
    case = case_for(spec, "diligence", True, True)
    if found is None:
        del case["context"]["mns_chat_acts"]
    else:
        case["context"]["mns_chat_acts"] = found
    with pytest.raises(ValueError, match=error):
        score(spec, "diligence", case)
