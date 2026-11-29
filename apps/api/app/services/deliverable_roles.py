"""Deliverable slots and their flow_config roles (L547): any number and kind of deliverables per task."""
from collections.abc import Iterable, Mapping


def deliverable_slots(materials: Iterable) -> set[str]:
    """A task's deliverable slots: the deliverable key of each candidate-visible material (row or model)."""
    slots = set()
    for material in materials:
        metadata = (material.get("metadata") if isinstance(material, Mapping) else material.metadata) or {}
        slot = metadata.get("deliverable")
        if metadata.get("candidate_visible") is True and isinstance(slot, str) and slot.strip():
            slots.add(slot)
    return slots


def check_deliverable_roles(roles: Mapping[str, str] | None, materials: Mapping[str, Iterable]) -> None:
    """Per task: every slot mapped, exactly one primary, no role twice. Tasks may share a role."""
    for attempt, rows in materials.items() if roles is not None else ():
        slots = deliverable_slots(rows)
        task_roles = sorted(roles.get(slot, "") for slot in slots)
        problem = (f"unmapped:{min(slots - set(roles))}" if "" in task_roles else
                   f"primary_count:{task_roles.count('primary')}" if task_roles.count("primary") != 1 else
                   next((f"role_repeated:{a}" for a, b in zip(task_roles, task_roles[1:]) if a == b), None))
        if problem:
            raise ValueError(f"flow_config_deliverable_roles_mismatch:{attempt}:{problem}")
