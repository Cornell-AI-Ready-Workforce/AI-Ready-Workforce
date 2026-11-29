"""The Assistant prompt blocks for HTML files (assistant_policy.yaml): the deck, output and
source contracts, each rendered only when the visible workspace has such a slot or file."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

import yaml

from app.services.assistant import POLICY_PATH


@lru_cache(maxsize=1)
def _contracts() -> dict[str, str]:
    raw = yaml.safe_load(POLICY_PATH.read_text(encoding="utf-8"))
    output = raw["output_contract"]
    return {
        "deck_contract": raw["deck_contract"],
        "source_contract": raw["source_contract"],
        "output_contract": "\n".join(output[key] for key in ("before_deck_layout", "after_deck_layout")),
        "output_deck_contract": "\n".join(output[key] for key in (
            "before_deck_layout", "deck_layout", "after_deck_layout")),
    }


def render_html_contracts(visible_workspace: dict[str, Any]) -> list[str]:
    """Deck and output blocks follow the deliverable slots; the source block follows the files."""
    slots = visible_workspace.get("deliverable_slots", [])
    slot_modes = {slot.get("content_mode") for slot in slots}
    output_key = "output_deck_contract" if any(
        slot.get("content_mode") == "output_html_v1" and slot.get("profile") == "deck" for slot in slots
    ) else "output_contract"
    file_modes = {artifact.get("content_mode") for artifact in visible_workspace.get("artifacts", [])}
    return [_contracts()[key] for key, present in (
        ("deck_contract", "deck_html_v1" in slot_modes),
        (output_key, "output_html_v1" in slot_modes),
        ("source_contract", "source_html_v1" in file_modes),
    ) if present]
