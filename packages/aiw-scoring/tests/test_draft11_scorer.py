"""Draft 11 scorer integration with synthetic acts and tier files."""

import json

import fastjsonschema
import pytest
from draft7_fixture import FACTS, context, empty, event, named, packet

from aiw_scoring import draft11_tiers, step_items_v6, step_prompts_v6
from aiw_scoring.draft11_tiers import FILENAME, REMOVED_ITEMS, freeze_tiers
from aiw_scoring.step_acts_v6 import actor_errors
from aiw_scoring.step_context import scoring_context
from aiw_scoring.step_items_v6 import DESCRIPTION, DISCERNMENT
from aiw_scoring.step_join_v6 import derive_v6
from aiw_scoring.step_markers_v6 import required_markers
from aiw_scoring.step_validation_v6 import validate_v6


@pytest.fixture
def d11_package(tmp_path, monkeypatch, request):
    removed = REMOVED_ITEMS | getattr(request, "param", frozenset())
    monkeypatch.setattr(draft11_tiers, "REMOVED_ITEMS", removed)
    monkeypatch.setattr(step_items_v6, "REMOVED_ITEMS", removed)
    tiers = json.loads((step_prompts_v6.BASELINE / "tiers.json").read_bytes())
    tiers = {i: row for i, row in tiers.items() if i not in removed}
    if "dis_12" not in removed:
        tiers["dis_12"] = dict(tier="hard", guess=False)
    tiers["des_20"] = dict(tier="hard", guess=False)
    freeze_tiers(tmp_path / FILENAME, tiers)
    (tmp_path / "snap-d11-r1.sha256").touch()
    monkeypatch.setattr(step_prompts_v6, "BASELINE", tmp_path)
    return tmp_path


def current_context():
    events = packet()["trace"]
    for entry in events:
        if entry["kind"] == "person_message":
            entry["body"] = "Flyer"
    return context(events)


def current_data(dim):
    data = empty(dim)
    if dim == "description":
        data["des_specific_requirements"] = []
    mappings = {"description": DESCRIPTION, "discernment": DISCERNMENT}
    for i, field in mappings.get(dim, {}).items():
        if f"{dim[:3]}_{i}" in draft11_tiers.REMOVED_ITEMS:
            data.pop(field, None)
    fields = {
        "del_1": ("del_splits",),
        "del_2": ("del_keeps_part",),
        "del_3": ("del_asks_approach",),
        "del_4": ("del_keeps_from_ai",),
        "del_5": ("del_reassigns", "del_ai_step_fails"),
        "del_10": ("del_acts_on_findings",),
        "del_11": ("del_directs_on_draft",),
        "dil_1": ("dil_named_checks",),
        "dil_2": ("dil_general_checks",),
        "dil_3": ("dil_source_comparisons",),
        "dil_8": ("dil_hand_edits",),
    }
    for item in draft11_tiers.REMOVED_ITEMS:
        for field in fields.get(item, ()):
            data.pop(field, None)
    if dim == "discernment" and "dis_12" not in draft11_tiers.REMOVED_ITEMS:
        data["dis_content_changes"] = []
    return data


def test_current_choice_schema_validates_and_scores_without_removed_hold_field(d11_package):
    data = current_data("delegation")
    data["del_choices"] = [
        dict(id="c1", decided_by=["M1"], handed_with_basis=[]),
        dict(id="c2", decided_by=[], handed_with_basis=["M2"]),
    ]
    ctx = current_context()
    assert validate_v6("delegation", data, FACTS, ctx, scorer="draft_11")[1] == []
    row = derive_v6("delegation", data, FACTS, 2, ctx, scorer="draft_11")
    assert row["item_statuses"]["del_6"] == row["item_statuses"]["del_9"] == "yes"
    assert row["raw_answer"] == data


@pytest.mark.parametrize("dim", ["description", "delegation", "discernment", "diligence"])
def test_current_inventory_and_frozen_tiers_reach_derived_cells(dim, d11_package):
    row = derive_v6(dim, current_data(dim), FACTS, 2, current_context(), scorer="draft_11")
    assert row["scorer"] == "draft_11"
    assert not REMOVED_ITEMS & (row["item_statuses"].keys() | {i["id"] for i in row["items"]})
    if dim == "discernment":
        assert next(i for i in row["items"] if i["id"] == "dis_12")["tier"] == "hard"
    (d11_package / FILENAME).write_text("{}")
    with pytest.raises(ValueError, match="hash_mismatch"):
        derive_v6(dim, current_data(dim), FACTS, 2, current_context(), scorer="draft_11")


def test_description_counts_only_before_output_acts(d11_package):
    data = current_data("description")
    data["des_writes"] = dict(answer="yes", acts=["M1"])
    data["des_new_content"] = ["M1", "M2"]
    data["des_condition"] = ["M2"]
    row = derive_v6("description", data, FACTS, 2, current_context(), scorer="draft_11")
    assert next(i for i in row["items"] if i["id"] == "des_3")["acts"] == ["M1"]
    assert row["item_statuses"]["des_16"] == "no"
    assert row["raw_answer"]["des_new_content"] == ["M1", "M2"]


def test_content_change_requires_existing_output_and_a_person_act(d11_package):
    data = current_data("discernment")
    data["dis_content_changes"] = [dict(act="M1"), dict(act="M2")]
    data["dis_fixes_form"] = [dict(act="M1")]
    row = derive_v6("discernment", data, FACTS, 2, current_context(), scorer="draft_11")
    assert row["item_statuses"]["dis_12"] == "yes"
    assert row["item_statuses"]["dis_3"] == "no"
    assert next(i for i in row["items"] if i["id"] == "dis_12")["acts"] == ["M2"]
    data["dis_content_changes"] = [dict(act="A1")]
    assert actor_errors("discernment", data, current_context(), scorer="draft_11") == [
        dict(field="dis_content_changes.0.act", error="person_act_kind")
    ]


@pytest.mark.parametrize(
    "body,position,other_file,before_any,after_any",
    [
        ("Revise the Flyer and Form.", 1, False, True, True),
        ("Check it.", 1, False, True, True),
        ("Check it.", 2, False, False, True),
        ("Check it.", 0, False, True, False),
        ("Revise the Flyer.", 1, False, False, True),
        ("Write the Form.", 1, False, True, False),
        ("Revise the Flyer and Form.", 2, True, False, True),
        ("Check it.", 2, True, True, True),
    ],
)
def test_independent_timing_keeps_eligible_acts_and_names_drop_answer(
    d11_package, body, position, other_file, before_any, after_any
):
    events = [event("R1", "ai_revision", doc="Flyer"), event("R2", "ai_revision", doc="Form")]
    events.insert(position, event("M1", "person_message", body=body))
    parsed = packet(events)
    if other_file:
        parsed["starting"] = [dict(id="R0", title="Notes")]
    ctx = scoring_context(parsed, FACTS, 6)
    rows = {}
    for dim in ("description", "discernment", "diligence"):
        data = current_data(dim)
        if dim == "description":
            data["des_new_content"] = ["M1"]
        elif dim == "discernment":
            data.update(dis_fixes_form=[dict(act="M1")], dis_content_changes=[dict(act="M1")])
        else:
            data["dil_general_checks"] = [dict(act="M1", basis="none")]
            data["dil_named_checks"] = [named(act="M1", reported=None, closed="open")]
        rows[dim] = derive_v6(dim, data, FACTS, 2, ctx, scorer="draft_11")
        assert rows[dim]["raw_answer"] == data
    for dim, item, field, keep in (
        ("description", "des_3", "des_new_content", before_any),
        ("discernment", "dis_3", "dis_fixes_form", after_any),
        ("discernment", "dis_12", "dis_content_changes", after_any),
        ("diligence", "dil_2", "dil_general_checks", after_any),
        ("diligence", "dil_1", "dil_named_checks", True),
    ):
        row = rows[dim]
        assert row["item_statuses"][item] == ("yes" if keep else "no")
        assert next(i for i in row["items"] if i["id"] == item)["acts"] == (["M1"] if keep else [])
        drops = [drop for drop in row["record"].get("timing_drops", []) if drop["field"] == field]
        assert drops == (
            []
            if keep
            else [
                dict(
                    field=field,
                    act="M1",
                    answer="before_any" if dim == "description" else "after_any",
                    value=False,
                )
            ]
        )


@pytest.mark.parametrize(
    "dim,field",
    [
        ("description", "des_new_content"),
        ("description", "des_sources"),
        ("description", "des_goal"),
        ("description", "des_ask_first"),
        ("description", "des_specific_requirements"),
        ("delegation", "del_choices"),
        ("delegation", "del_reassigns"),
        ("discernment", "dis_fixes_form"),
        ("discernment", "dis_content_changes"),
        ("diligence", "dil_named_checks"),
    ],
)
def test_missing_active_answer_field_raises(dim, field, d11_package):
    data = current_data(dim)
    del data[field]
    with pytest.raises(KeyError, match=field):
        derive_v6(dim, data, FACTS, 2, current_context(), scorer="draft_11")


def test_specific_requirements_and_restored_items_use_before_file_output(d11_package):
    data = current_data("description")
    for field in ("des_specific_requirements", "des_goal", "des_ask_first"):
        data[field] = ["M1", "M2"]
    row = derive_v6("description", data, FACTS, 2, current_context(), scorer="draft_11")
    for item in ("des_20", "des_2", "des_13"):
        assert next(i for i in row["items"] if i["id"] == item)["acts"] == ["M1"]
    data["des_specific_requirements"] = ["M404"]
    _, errors = validate_v6(
        "description",
        data,
        FACTS,
        current_context(),
        prompt=dict(validate=fastjsonschema.compile({"type": "object"})),
        scorer="draft_11",
    )
    assert dict(field="des_specific_requirements", error="unknown_packet_id") in errors


def test_named_check_before_output_counts_but_general_check_does_not(d11_package):
    data = current_data("diligence")
    data["dil_named_checks"] = [named(act="M1", reported=None, closed="open")]
    data["dil_general_checks"] = [dict(act="M1", basis="none")]
    row = derive_v6("diligence", data, FACTS, 2, current_context(), scorer="draft_11")
    assert row["item_statuses"]["dil_1"] == "yes"
    assert row["item_statuses"]["dil_2"] == "no"
    assert row["early_check_requests"] == [dict(act="M1", basis="none")]


def test_pending_tiers_collect_answers_without_assigning_levels(d11_package):
    from aiw_scoring.draft11_tiers import PENDING_ITEMS, load_frozen_tiers

    path = d11_package / FILENAME
    rows = load_frozen_tiers(path)
    path.unlink()
    path.with_suffix(".json.sha256").unlink()
    rows.update({item: dict(tier="pending", guess=True) for item in PENDING_ITEMS})
    freeze_tiers(path, rows)
    data = current_data("description")
    data["des_specific_requirements"] = ["M1"]
    row = derive_v6("description", data, FACTS, 2, current_context(), scorer="draft_11")
    assert row["item_statuses"]["des_20"] == "yes"
    assert row["level"] is None and row["score"] is None
    assert row["reasons"] == ["pending_tiers"]
    with pytest.raises(ValueError, match="pending_tiers"):
        load_frozen_tiers(path)


def test_dis3_cut_preserves_case1_unknown_in_scorer_and_calibration(d11_package):
    from aiw_scoring.draft11_tiers import remap_cells
    from aiw_scoring.step_context import scoring_context

    text = (
        "## Trace\n\n**M1** · 00:00 · Person message\n\n"
        "**A1** · 00:01 · AI message\n\n**M2** · 00:02 · Person message\n\n"
        "**X1** · 00:03 · AI did not reply to M2 (after 1 s)\n"
    )
    ctx = scoring_context(text, FACTS, 6)
    data = current_data("discernment")
    data["dis_fixes_form"] = [dict(act="M2")]
    data["cannot_assess_items"] = [
        dict(item=item, reason=reason, ref=ref, note="")
        for item, (reason, ref) in required_markers(
            "discernment", data, FACTS, ctx, scorer="draft_11"
        ).items()
    ]
    row = derive_v6("discernment", data, FACTS, 2, ctx, scorer="draft_11")
    cells = {
        "r": {
            ("s", "description"): dict(item_statuses={}, items=[]),
            ("s", "discernment"): dict(
                item_statuses={"dis_3": "yes"}, items=[dict(id="dis_3", status="yes", acts=["M2"])]
            ),
        }
    }
    mapped = remap_cells(cells, {"s": text})["r"]["s", "discernment"]
    assert row["item_statuses"]["dis_3"] == "cannot_assess"
    assert mapped["item_statuses"]["dis_3"] == "cannot_assess"


@pytest.mark.parametrize(
    "dim,d11_package",
    [
        ("description", {"des_3", "des_13", "des_16"}),
        ("delegation", {"del_2", "del_3", "del_5", "del_10", "del_11"}),
        ("discernment", {"dis_3", "dis_12"}),
        ("diligence", {"dil_1", "dil_2", "dil_6", "dil_7", "dil_8"}),
    ],
    indirect=["d11_package"],
)
@pytest.mark.parametrize("case", ["complete", "failed_turn", "missing_final"])
def test_later_binary_removal_reaches_validation_and_derivation(dim, d11_package, case):
    data, ctx = current_data(dim), current_context()
    if case == "failed_turn":
        ctx.update(case=1, failed_turns={"X1": "M1"})
        ctx["act_positions"]["X1"] = 1
        ctx["packet_ids"].append("X1")
    elif case == "missing_final":
        ctx["missing_final_refs"] = ["MISSING: final deliverables in the submission event"]
        ctx["code_facts"]["diligence_unknown_reasons"] = ["missing_current_revision"]
    required = required_markers(dim, data, FACTS, ctx, scorer="draft_11")
    assert not draft11_tiers.REMOVED_ITEMS & required.keys()
    data["cannot_assess_items"] = [
        dict(item=item, reason=reason, ref=ref, note="") for item, (reason, ref) in required.items()
    ]
    _, errors = validate_v6(
        dim,
        data,
        FACTS,
        ctx,
        prompt=dict(validate=fastjsonschema.compile({"type": "object"})),
        scorer="draft_11",
    )
    assert not errors
    row = derive_v6(dim, data, FACTS, 2, ctx, scorer="draft_11")
    assert not draft11_tiers.REMOVED_ITEMS & (
        row["item_statuses"].keys() | {item["id"] for item in row["items"]}
    )
