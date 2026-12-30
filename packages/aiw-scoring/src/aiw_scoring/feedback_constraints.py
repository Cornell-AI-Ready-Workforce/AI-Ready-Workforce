"""Rubric boundaries shared by the card writer and feedback readers."""

from collections.abc import Mapping


def feedback_step_constraints(step_id: str, facts: Mapping) -> dict:
    """Description's content steps exclude decisions even in units without Delegation.

    Keep these boundaries on the step so the card, chat and tip readers use the same
    task facts. A decision and a separate content direction can share a message id.
    """
    if step_id not in ("des_3", "des_20"):
        return {}
    return {
        "credit_conditions": {
            "requires_content_beyond_brief": step_id == "des_3",
            "before_first_ai_revision_of_target_file": True,
            "choosing_an_ai_option_counts": False,
            "excluded_decisions": [
                {"name": choice["name"], "principal_part": choice["principal_part"]}
                for choice in facts["open_choices"]
            ],
        }
    }
