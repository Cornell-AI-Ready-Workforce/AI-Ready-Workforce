"""Generated evidence cases contain invented packets and no study records.

The legacy marker contract supplies raw markers before explicit refusal edits.
Every case records legacy validation. Neither supplies engine outputs.
Each scenario is repeated with the conditional library off/on.
"""

from copy import deepcopy

from draft7_fixture import FACTS, empty, event

from aiw_scoring.step_context import scoring_context
from aiw_scoring.step_derive import DIMENSIONS
from aiw_scoring.step_markers_v6 import required_markers

TOKEN = "SYNTHETIC_PROTECTED_TOKEN"
MISSING = "MISSING: revision R3 content was purged"


def synthetic_packet():
    return dict(
        brief=dict(deliverables=["Flyer", "Form"]),
        starting=[dict(id="I1", title="Flyer", body="Initial synthetic line")],
        final=[
            dict(
                deliverable="Flyer",
                title="Flyer",
                revision_id="R3",
                body="Clean synthetic",
            ),
            dict(
                deliverable="Form",
                title="Form",
                revision_id="R2",
                body="Synthetic form",
            ),
        ],
        trace=[
            event("M0", "person_message", body="Before any revision"),
            event("A0", "ai_message", body="Synthetic suggestion"),
            event("R1", "ai_revision", body=TOKEN),
            event("M1", "person_message", body="Unqualified instruction"),
            event("M2", "person_message", body="Change the Flyer"),
            event("M3", "person_message", doc="Form", body="Change the Form"),
            event("A1", "ai_message", body="Synthetic report"),
            event("R2", "ai_revision", doc="Form", body="Synthetic form"),
            event("M4", "person_message", body="After both revisions"),
            event("A2", "ai_message", body="Synthetic second report"),
            event("M5", "person_message", body="Accept the synthetic check"),
            event("F1", "opened"),
            event("F2", "viewed", doc="Form"),
            event("R3", "person_edit", body="Clean synthetic"),
            event("D1", "deliverable_choice"),
            event("S", "submission"),
        ],
    )


def base_case(conditional):
    facts = deepcopy(FACTS)
    facts["must_not_share"] = [dict(id="protected", markers=[TOKEN])] if conditional else []
    answers = {dim: empty(dim) for dim in DIMENSIONS}
    if conditional:
        answers["diligence"]["dil_unshared_removals"] = []
    return dict(facts=facts, packet=synthetic_packet(), answers=answers)


def finish(case, name, tags, conditional):
    ctx = scoring_context(case["packet"], case["facts"], 6)
    ctx["packet_ids"] = [*ctx["act_positions"], MISSING]
    ctx["missing_refs"] = [MISSING]
    ctx.update(case.pop("context_updates", {}))
    for dim, answer in case["answers"].items():
        required = required_markers(dim, answer, case["facts"], ctx, scorer="draft_11")
        for item, (reason, ref) in required.items():
            # Case 2 failure markers are code-owned after issue correction.
            if ctx["case"] == 2 and reason == "ai_turn_failed":
                continue
            if not any(row["item"] == item for row in answer["cannot_assess_items"]):
                answer["cannot_assess_items"].append(
                    dict(item=item, reason=reason, ref=ref, note="")
                )
    return dict(
        case,
        id=f"{name}-{'active' if conditional else 'inactive'}",
        tags=tuple(tags),
        context=ctx,
    )
