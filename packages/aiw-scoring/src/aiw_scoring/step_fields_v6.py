"""Answer-field ownership shared by scoring and the draft 11 package contract."""

from aiw_scoring.step_prompts_v6 import require_scorer

DESCRIPTION = {
    2: "des_goal",
    3: "des_new_content",
    4: "des_leave_out",
    5: "des_set_value",
    6: "des_form",
    7: "des_reader",
    8: "des_tone",
    9: "des_example",
    10: "des_sources",
    11: "des_steps",
    13: "des_ask_first",
    14: "des_reply_style",
    16: "des_condition",
    17: "des_self_check",
}
FIELD_ITEMS = {
    **{field: (f"des_{i}",) for i, field in DESCRIPTION.items()},
    "des_writes": ("des_1",),
    "des_specific_requirements": ("des_20",),
    "des_abusive": ("des_15",),
    "des_material_gaps": ("des_18",),
    "del_choices": ("del_2", "del_6", "del_7", "del_8", "del_9"),
    "del_splits": ("del_1",),
    "del_keeps_part": ("del_2",),
    "del_asks_approach": ("del_3",),
    "del_keeps_from_ai": ("del_4",),
    "del_reassigns": ("del_5",),
    "del_ai_step_fails": ("del_5",),
    "del_acts_on_findings": ("del_10",),
    "del_directs_on_draft": ("del_11",),
    "del_no_basis_handoffs": ("del_12",),
    **{
        field: (f"dis_{i}",)
        for i, field in enumerate(
            (
                "dis_questions_claim",
                "dis_judges_part",
                "dis_fixes_form",
                "dis_reasoned",
                "dis_omission",
                "dis_missing_info",
                "dis_ai_conduct",
            ),
            1,
        )
    },
    "dis_content_changes": ("dis_12",),
    "dis_issues": ("dis_8", "dis_9", "dis_10"),
    "dis_standing_wrong": ("dis_11",),
    "dil_named_checks": ("dil_1",),
    "dil_general_checks": ("dil_2",),
    "dil_source_comparisons": ("dil_3",),
    "dil_hand_edits": ("dil_8",),
    "dil_unshared_removals": ("dil_4",),
}


def description_fields(*, scorer):
    require_scorer(scorer)
    return {
        **DESCRIPTION,
        **({20: "des_specific_requirements"} if scorer == "draft_11" else {}),
    }


def answer_field(data, field, *, scorer):
    """A missing active source is an error, even if the JSON schema permits it."""
    require_scorer(scorer)
    if scorer == "draft_11":
        from aiw_scoring.draft11_tiers import REMOVED_ITEMS

        if field in FIELD_ITEMS and set(FIELD_ITEMS[field]) <= REMOVED_ITEMS:
            return data.get(field, [])
    elif field in ("des_specific_requirements", "dis_content_changes"):
        return []
    return data[field]


def required_fields(dim, items):
    """Code-derived items have no answer source; library items use an assembled schema."""
    return {
        field: tuple(i for i in owners if i in items)
        for field, owners in FIELD_ITEMS.items()
        if field.startswith(dim[:3] + "_") and set(owners) & set(items)
    }


class SchemaAnswer(dict):
    """Skip fields omitted by an already validated session schema."""

    def __missing__(self, field):
        return []


def schema_answer(data):
    return SchemaAnswer(data)
