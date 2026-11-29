"""Opus wire-02 regressions on invented packets and scorer inputs."""

import pytest
from draft7_fixture import FACTS, context, empty, event, mark, packet

from aiw_scoring.step_context import scoring_context
from aiw_scoring.step_join_v6 import derive_v6
from aiw_scoring.step_validation_v6 import validate_v6
from aiw_scoring.tier_levels import derive_level, tiers_from_shares


def test_label_title_join_through_validation_and_derive():
    p = packet(
        [
            event("R1", "ai_revision", "outputs/plan.md"),
            event("R2", "person_edit", "outputs/plan.md"),
        ]
    )
    p["brief"]["deliverables"] = ["Plan"]
    p["final"] = [
        dict(deliverable="Plan", title="outputs/plan.md", revision_id="R2", body="Synthetic")
    ]
    ctx = scoring_context(p, FACTS, 6)
    d = empty("diligence")
    d["dil_hand_edits"] = [dict(act="R2", effect="improves", tie="T1")]
    assert validate_v6("diligence", d, FACTS, ctx, scorer="draft_11")[1] == []
    row = derive_v6("diligence", d, FACTS, 2, ctx, scorer="draft_11")
    assert all(row["item_statuses"][f"dil_{i}"] == "yes" for i in (6, 7, 8))
    assert row["code_facts"]["last_ai_acts"] == {"Plan": "R1"}
    assert next(i for i in row["items"] if i["id"] == "dil_8")["acts"] == ["R2"]


@pytest.mark.parametrize(
    "final", [[], [dict(deliverable="Plan", title=None, body="MISSING: final")]]
)
def test_missing_title_does_not_silently_use_label(final):
    p = packet([event("R1", "ai_revision", "Plan")])
    p["brief"]["deliverables"], p["final"] = ["Plan"], final
    ctx = scoring_context(p, FACTS, 6)
    assert ctx["code_facts"]["changed_by_ai"] == {"Plan": False}
    assert ctx["code_facts"]["diligence_unknown_reasons"] == ["missing_deliverable_title"]


def test_dis11_accepts_either_missing_final_but_not_an_unrelated_missing_record():
    ctx, d = context(), empty("discernment")
    refs = ["MISSING: first final", "MISSING: second final"]
    ctx["missing_final_refs"] = refs
    ctx["missing_refs"] += refs
    for ref in refs:
        d["cannot_assess_items"] = [mark("dis_11", ref)]
        assert validate_v6("discernment", d, FACTS, ctx, scorer="draft_11")[1] == []
    d["cannot_assess_items"] = [mark("dis_11")]
    assert validate_v6("discernment", d, FACTS, ctx, scorer="draft_11")[1]


@pytest.mark.parametrize(
    "item,dim", [("dil_8", "diligence"), ("del_5", "delegation"), ("dil_4", "diligence")]
)
def test_ignored_markers_are_repair_errors(item, dim):
    d = empty(dim)
    d["cannot_assess_items"] = [mark(item)]
    expected = "schema:enum" if item in ("dil_8", "dil_4") else "marker_not_used"
    assert expected in {
        e["error"] for e in validate_v6(dim, d, FACTS, context(), scorer="draft_11")[1]
    }


@pytest.mark.parametrize("dim,item", [("description", "des_15"), ("delegation", "del_12")])
def test_future_unknown_fault_markers_remain_accepted(dim, item):
    d = empty(dim)
    d["cannot_assess_items"] = [mark(item)]
    assert validate_v6(dim, d, FACTS, context(), scorer="draft_11")[1] == []


@pytest.mark.parametrize(
    "floor,fault,leak",
    [
        (False, "cannot_assess", False),
        (None, "cannot_assess", False),
        (None, False, "cannot_assess"),
        ("cannot_assess", False, False),
    ],
)
def test_exact_levels_do_not_list_unknown_reasons(floor, fault, leak):
    row = derive_level([dict(id="x", tier="hard", status="no")], floor, {"fault": fault}, leak)
    assert not row["lower_bound"]
    assert not any(reason.endswith("_unknown") for reason in row["reasons"])


def test_no_share_override_preserves_starting_guess_and_known_items():
    tiers = tiers_from_shares({"dil_1": 0.29}, {"dil_4": "hard"})
    assert tiers["dil_4"] == {"tier": "hard", "guess": True}
    assert tiers["dil_1"] == {"tier": "medium", "guess": False}
    assert len(tiers) == 41


def test_unknown_override_id_is_an_error():
    with pytest.raises(ValueError, match="unknown_item"):
        tiers_from_shares({"dil_1": 0.29}, {"typo": "hard"})
