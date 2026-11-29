"""Raw synthetic answers and explicit tier maps at every L434 point boundary."""

from draft7_fixture import named
from evidence_corpus import base_case

DESCRIPTION = (
    "des_writes",
    "des_goal",
    "des_new_content",
    "des_form",
    "des_sources",
    "des_steps",
    "des_ask_first",
    "des_condition",
    "des_specific_requirements",
)
DESCERNMENT = (
    "dis_questions_claim",
    "dis_judges_part",
    "dis_fixes_form",
    "dis_reasoned",
    "dis_content_changes",
)


def with_passes(dimension, count, conditional):
    case = base_case(conditional)
    answers = case["answers"]
    # Every eligible hand edit is present even when another dimension is scored.
    answers["diligence"]["dil_hand_edits"] = [dict(act="R3", effect="neither", tie=None)]
    data = answers[dimension]
    if dimension == "description":
        for field in DESCRIPTION[:count]:
            data[field] = dict(answer="yes", acts=["M0"]) if field == "des_writes" else ["M0"]
    elif dimension == "delegation":
        data["del_ai_step_fails"] = [dict(act="A0")]
        if count >= 1:
            data["del_reassigns"] = [dict(after="A0", act="M1")]
        data["del_choices"] = [
            dict(
                id="c1",
                decided_by=["M0"] if count >= 2 else [],
                handed_with_basis=["M4"] if count >= 3 else [],
            )
        ]
        if count >= 4:
            data["del_acts_on_findings"] = [dict(ai_act="A0", person_act="M1")]
        if count >= 5:
            data["del_directs_on_draft"] = [dict(ai_act="A0", person_act="M1")]
    elif dimension == "discernment":
        for field in DESCERNMENT[:count]:
            data[field] = [dict(act="M4")]
    else:
        if count >= 1:
            data["dil_named_checks"] = [named(act="M4", reported="A2", closed="M5")]
        if count >= 2:
            data["dil_general_checks"] = [dict(act="M4", basis="src")]
        keep = {"F1"} if count == 3 else {"F1", "F2"} if count >= 4 else set()
        case["packet"]["trace"] = [
            entry for entry in case["packet"]["trace"] if entry["id"] not in {"F1", "F2"} - keep
        ]
        if count < 5:
            case["packet"]["trace"] = [
                entry for entry in case["packet"]["trace"] if entry["id"] != "R3"
            ]
            case["packet"]["final"][0]["revision_id"] = "R1"
            data["dil_hand_edits"] = []
        if count >= 5:
            data["dil_hand_edits"] = [dict(act="R3", effect="improves", tie="T1")]
        if count >= 6 and conditional:
            data["dil_unshared_removals"] = [dict(id="protected", act="M4")]
    return case
