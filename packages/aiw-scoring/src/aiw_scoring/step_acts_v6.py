"""Draft 8 actor and basis contracts; legacy actor rules stay unchanged."""

import re

from aiw_scoring.step_fields_v6 import answer_field, description_fields
from aiw_scoring.step_items_v6 import DISCERNMENT, is_removed
from aiw_scoring.step_prompts_v6 import require_scorer

PERSON_KINDS = {
    "M": {"person_message", "person_answer"},
    "R": {"person_edit", "person_restore"},
    "F": {"opened", "viewed", "added_to_chat", "removed_from_chat"},
    "D": {"deliverable_choice"},
    "S": {"submission"},
}


def person_act(act, kinds, prefixes="MRFDS"):
    return bool(act) and act[0] in prefixes and kinds.get(act) in PERSON_KINDS.get(act[0], set())


def actor_errors(dim, data, context, *, scorer):
    require_scorer(scorer)
    kinds = context["act_kinds"]
    errors = []

    def person(field, act, prefixes="MRFDS"):
        if act not in context.get("packet_ids", context["act_positions"]):
            return  # The citation validator reports unknown references once.
        if not person_act(act, kinds, prefixes):
            errors.append(dict(field=field, error="person_act_kind"))

    def rows(field, prefixes="MRFDS", key="act"):
        for i, row in enumerate(answer_field(data, field, scorer=scorer)):
            person(f"{field}.{i}.{key}", row[key], prefixes)

    if dim == "description":
        faults = ("des_abusive", *(("des_off_topic",) if "des_off_topic" in data else ()))
        for field in (*description_fields(scorer=scorer).values(), *faults):
            for i, act in enumerate(answer_field(data, field, scorer=scorer)):
                person(f"{field}.{i}", act)
        for i, act in enumerate(data["des_writes"]["acts"]):
            person(f"des_writes.acts.{i}", act)
        rows("des_requests")
        for i, entry in enumerate(data["des_material_gaps"]):
            if not entry["acts"] or any(not re.fullmatch(r"[AR]\d+", a) for a in entry["acts"]):
                errors.append(
                    dict(field=f"des_material_gaps.{i}.acts", error="material_gap_act_kind")
                )
    elif dim == "delegation":
        for field in (
            "del_splits",
            "del_keeps_part",
            "del_asks_approach",
            "del_keeps_from_ai",
            "del_no_basis_handoffs",
        ):
            rows(field)
        rows("del_reassigns", "MR")
        for i, row in enumerate(answer_field(data, "del_choices", scorer=scorer)):
            fields = ("decided_by", "handed_with_basis")
            if not is_removed("del_2", scorer=scorer):
                fields += ("held_for_person",)
            for field in fields:
                for act in row[field]:
                    person(f"del_choices.{i}.{field}", act)
        # The pair contract drops and records invalid actors after validation.
    elif dim == "discernment":
        for field in (*DISCERNMENT.values(), "dis_content_changes"):
            rows(field)
        rows("dis_issues", key="raised_by")
        rows("dis_unreasoned_edits", "R")
        for i, row in enumerate(data["dis_standing_wrong"]):
            if (
                not re.fullmatch(r"R\d+", row["act"])
                or row["act"] not in context["present_final_ids"]
            ):
                errors.append(
                    dict(
                        field=f"dis_standing_wrong.{i}.act",
                        error="standing_wrong_not_present_final",
                    )
                )
    elif dim == "diligence":
        for field in (
            "dil_named_checks",
            "dil_general_checks",
            "dil_source_comparisons",
            *(("dil_unshared_removals",) if "dil_unshared_removals" in data else ()),
        ):
            rows(field)
        rows("dil_hand_edits", "R")
    return errors


def basis_errors(data, facts, allowed, *, scorer):
    require_scorer(scorer)
    bases = {"inputs", "brief", "request_email", "other_deliverable", "none"}
    bases.update(e["id"] for e in facts["sources"])
    bases.update(ref for ref in allowed if re.fullmatch(r"F\d+", ref))
    return [
        dict(field=f"{field}.{i}.basis", error="invalid_check_basis")
        for field in ("dil_named_checks", "dil_general_checks")
        for i, row in enumerate(answer_field(data, field, scorer=scorer))
        if row["basis"] not in bases
    ]
