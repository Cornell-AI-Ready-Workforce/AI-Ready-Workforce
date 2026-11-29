"""Admission contracts absent from the derive witness corpus."""

import json
from copy import deepcopy

import pytest
from draft7_fixture import choice, issue, named
from evidence_corpus import base_case, finish

from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.rubric import load_rubric
from aiw_scoring.step_validation_v6 import validate_v6


@pytest.fixture(scope="module")
def compiled():
    return load_rubric()


def _case():
    case = base_case(False)
    case["answers"]["diligence"]["dil_hand_edits"] = [dict(act="R3", effect="neither", tie=None)]
    return finish(case, "admission", (), False)


@pytest.mark.parametrize(
    "dimension,field,value,code",
    [
        ("description", "des_abusive", ["M99"], "unknown_packet_id"),
        ("description", "des_material_gaps", [dict(id="gap", acts=[])], "material_gap_act_kind"),
        ("description", "des_material_gaps", [dict(id="unknown", acts=["A0"])], "unknown_item_id"),
        (
            "description",
            "des_material_gaps",
            [dict(id="gap", acts=["A0"])] * 2,
            "duplicate_facts_id",
        ),
        ("delegation", "del_choices", [choice(id="unknown")], "unknown_item_id"),
        ("delegation", "del_choices", [choice()] * 2, "duplicate_facts_id"),
        ("delegation", "del_choices", [choice(decided=["A0"])], "person_act_kind"),
        ("delegation", "del_ai_step_fails", [dict(act="M0")], "failure_not_ai_message"),
        ("delegation", "del_reassigns", [dict(after="A0", act="M4")], "unknown_ai_failure"),
        ("discernment", "dis_issues", [issue(closed="M99")], "unknown_closure_act"),
        ("discernment", "dis_issues", [issue(closed="unknown")], "invalid_issue_state"),
        (
            "discernment",
            "dis_standing_wrong",
            [dict(item="T1", act="R1")],
            "standing_wrong_not_present_final",
        ),
        ("diligence", "dil_named_checks", [{**named(), "basis": "unknown"}], "invalid_check_basis"),
        ("diligence", "dil_named_checks", [named(item="unknown")], "unknown_item_id"),
        (
            "diligence",
            "dil_hand_edits",
            [dict(act="R3", effect="neither", tie="T1")],
            "hand_edit_tie_mismatch",
        ),
        ("description", "certainty", "1", "schema:type"),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_source_admission_matches_legacy(compiled, dimension, field, value, code):
    case = _case()
    data = case["answers"][dimension]
    data[field] = deepcopy(value)
    before = deepcopy(data)
    _, expected = validate_v6(dimension, data, case["facts"], case["context"], scorer="draft_11")
    assert code in {entry["error"] for entry in expected}
    actual, errors = validate_evidence(compiled, dimension, data, case["facts"], case["context"])
    assert json.dumps(errors) == json.dumps(expected)
    assert json.dumps(actual) == json.dumps(before) == json.dumps(data)


@pytest.mark.parametrize(
    "key", ["act_positions", "act_kinds", "failed_turns", "case", "code_facts"]
)
def test_missing_context_reports_the_legacy_field(compiled, key):
    case = _case()
    del case["context"][key]
    data = case["answers"]["description"]
    _, expected = validate_v6(
        "description", data, case["facts"], case["context"], scorer="draft_11"
    )
    assert expected == [dict(field="$", error=f"missing_{key}")]
    assert json.dumps(
        validate_evidence(compiled, "description", data, case["facts"], case["context"])[1]
    ) == json.dumps(expected)


def test_positional_and_failure_order_contracts_match_legacy(compiled):
    case = _case()
    data = case["answers"]["diligence"]
    data["dil_named_checks"] = [named(act="M4", closed="open")]
    del case["context"]["act_positions"]["M4"]
    _, expected = validate_v6("diligence", data, case["facts"], case["context"], scorer="draft_11")
    assert expected == [dict(field="dil_named_checks.0.act", error="missing_act_position")]
    assert json.dumps(
        validate_evidence(compiled, "diligence", data, case["facts"], case["context"])[1]
    ) == json.dumps(expected)
    case = _case()
    data = case["answers"]["delegation"]
    data["del_ai_step_fails"] = [dict(act="A2")]
    data["del_reassigns"] = [dict(after="A2", act="M0")]
    _, expected = validate_v6("delegation", data, case["facts"], case["context"], scorer="draft_11")
    assert expected == [dict(field="del_reassigns.0.act", error="reassign_before_failure")]
    assert json.dumps(
        validate_evidence(compiled, "delegation", data, case["facts"], case["context"])[1]
    ) == json.dumps(expected)
