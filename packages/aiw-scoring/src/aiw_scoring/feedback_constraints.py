"""Rubric boundaries shared by the card writer and feedback readers."""

from collections.abc import Mapping

from aiw_scoring.evidence_primitives import issue_chain
from aiw_scoring.rubric_candidates import is_draft16


def praise_citations(step, cell) -> tuple[str, ...]:
    """Keep only the witnesses to this credit before checkpointing the card.

    The score stores a shared citation list for a graded chain and the full
    edit history for edit precedence. Neither identifies a particular success.
    """
    if step.answer != "yes":
        return step.acts
    if step.step_id == "dil_8":
        edits = cell["joined_answer"]["dil_hand_edits"]
        eligible = {edit["act"] for edit in edits if edit["effect"] == "improves"}
    elif step.step_id == "dis_8":
        eligible = {issue["raised_by"] for issue in cell["joined_answer"]["dis_issues"]}
    elif step.step_id == "dis_9":
        _, closed = issue_chain(cell["joined_answer"]["dis_issues"], "any_closed")
        eligible = {act for issue in closed for act in (issue["raised_by"], issue["closed_by"])}
    else:
        return step.acts
    return tuple(ref for ref in step.acts if ref in eligible)


def check_praise_acts(steps, acts) -> dict[str, tuple[str, ...]]:
    """Limit check praise to independent evidence. Keep the scored steps intact.

    A named check can cite the request, an open file, the AI reply and a later
    closer. An open or a reply alone cannot establish an earlier check. The
    record does not identify every source the AI used after a disclosure.
    """
    shared = {
        ref
        for step in steps
        if step.step_id == "dil_10" and step.answer == "no"
        for ref in step.acts
    }
    if not shared:
        return {}
    end = next(i for i, act in enumerate(acts) if act["id"] in shared)
    if acts[end]["kind"] == "added_to_chat":
        # The store appends a sent message first, then its attached sources.
        while end and acts[end - 1]["kind"] == "added_to_chat":
            end -= 1
        if end and acts[end - 1]["kind"] in ("person_message", "person_answer"):
            end -= 1
    earlier = {
        act["id"]
        for act in acts[:end]
        if act["kind"] in ("person_message", "person_answer", "person_edit")
    }
    return {
        step.step_id: tuple(ref for ref in step.acts if ref in earlier)
        for step in steps
        if step.answer == "yes" and step.step_id in ("dil_1", "dil_2", "dil_9")
    }


def feedback_step_constraints(step_id: str, facts: Mapping, *, rubric) -> dict:
    """Credit conditions for feedback on a selected step.

    Description's content steps exclude decisions even in units without Delegation.
    Keep these boundaries on the step so the card, chat and tip readers use the same
    task facts. A decision and a separate content direction can share a message id.
    """
    if step_id == "del_11":
        rules = rubric.specification.get("derivation", {})
        return {"credit_conditions": {
            "new_section_or_deliverable_uses_ai_draft": True,
            "editing_existing_text_counts": False,
            "whole_draft_as_basis_counts": is_draft16(rules),
        }}
    if step_id == "dis_2":
        return {"credit_conditions": {
            "person_judges_a_feature_of_ai_output": True,
            "a_request_alone_counts": False,
        }}
    if step_id == "dis_4":
        return {
            "credit_conditions": {
                "judges_text_the_ai_wrote": True,
                "gives_the_persons_reason": True,
                "asking_to_repair_the_persons_own_edit_counts": False,
            }
        }
    any_time = rubric.description_any_time
    if step_id not in ("des_3", "des_20") and not (any_time and step_id == "des_16"):
        return {}
    decisions = [
        {"name": choice["name"], "principal_part": choice["principal_part"]}
        for choice in facts["open_choices"]
    ]
    if step_id == "des_16":
        return {"credit_conditions": {
            "names_the_thing_the_work_must_meet": True,
            "asking_for_a_check_counts": False,
            "asking_only_to_include_content_counts": False,
            "setting_length_form_or_style_counts": False,
            "setting_a_criterion_for_an_open_decision_counts": False,
            "excluded_decisions": decisions,
        }}
    conditions = {"requires_content_beyond_brief": step_id == "des_3"}
    if not any_time:
        conditions["before_first_ai_revision_of_target_file"] = True
    return {"credit_conditions": {
        **conditions,
        "choosing_an_ai_option_counts": False,
        "setting_length_form_or_style_counts": False,
        "excluded_decisions": decisions,
    }}
