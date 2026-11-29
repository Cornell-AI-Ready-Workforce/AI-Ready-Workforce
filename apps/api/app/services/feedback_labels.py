"""Authored feedback labels, frozen independently of prompt templates."""
import re
from collections.abc import Collection, Iterable, Mapping

from aiw_scoring.engine_api import label_lists

from app.services.deliverable_roles import deliverable_slots


def validated_feedback_labels(labels: dict) -> dict[str, str]:
    """The main deliverable first, one "<role>_label" per other deliverable role, the request source last (L547)."""
    keys = ["primary_label", *(key for key in labels if key not in ("primary_label", "primary_source_label")),
            "primary_source_label"]
    for key in keys:
        if re.fullmatch(r"[a-z][a-z0-9_]*_label", key) is None:
            raise ValueError(f"feedback_label_key_invalid:{key}")
        value = labels.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"feedback_label_required:{key}")
        if value[0].isupper():
            raise ValueError(f"feedback_label_case:{key}")
        if "{" in value or "}" in value:
            raise ValueError(f"feedback_label_braces:{key}")
    return {key: labels[key] for key in keys}


def feedback_labels_from_flow_config(config: dict, slots: Collection[str]) -> dict[str, str]:
    """The labels of one task (L547): one per role of the task's slots. Tasks may label one role differently."""
    labels = config.get("deliverable_labels") or {}
    by_role = {}
    for slot, role in (config.get("deliverable_roles") or {}).items():
        if slot in slots and by_role.setdefault(role, labels.get(slot)) != labels.get(slot):
            raise ValueError(f"feedback_label_conflict:{role}")
    return validated_feedback_labels({"primary_label": None, **{f"{role}_label": label for role, label in by_role.items()},
                                      "primary_source_label": config.get("primary_source_label")})


def check_task_feedback_labels(config: dict, materials_by_attempt: Mapping[str, Iterable]) -> None:
    """Every task's labels resolve, and no two deliverables of one task share a label."""
    for attempt, materials in materials_by_attempt.items():
        labels = feedback_labels_from_flow_config(config, deliverable_slots(materials))
        names = [value for key, value in labels.items() if key != "primary_source_label"]
        repeated = next((name for name in names if names.count(name) > 1), None)
        if repeated is not None:
            raise ValueError(f"feedback_label_repeated:{attempt}:{repeated}")


def feedback_labels_from_snapshot(snapshot: dict) -> dict[str, str]:
    """The labels of the session's task: the roles of its candidate-visible deliverable slots."""
    return feedback_labels_from_flow_config(snapshot.get("flow_config", {}),
                                            deliverable_slots(snapshot.get("pack", {}).get("materials", [])))


def feedback_labels_for_bundle(bundle: dict) -> dict[str, str]:
    return validated_feedback_labels(bundle.get("feedback_labels", {}))


def render_feedback_labels(text: str, labels: dict) -> str:
    labels = validated_feedback_labels(labels)
    for key, value in {**labels, **label_lists(labels)}.items():
        text = text.replace("{" + key + "}", value)
    return text
