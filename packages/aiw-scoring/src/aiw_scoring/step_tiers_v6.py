"""Authenticate the complete draft 8 starting tier table."""

import json

from aiw_scoring.step_items_v6 import ITEMS
from aiw_scoring.step_prompts_v6 import BASELINE
from aiw_scoring.tier_levels import POINTS


def load_tiers(*, library_items=()):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate_tier_key")
            result[key] = value
        return result

    rows = json.loads((BASELINE / "tiers.json").read_bytes(), object_pairs_hook=unique)
    expected = {item for items in ITEMS.values() for item in items} - {"dis_8_10"}
    expected.update(("dis_8", "dis_9", "dis_10", "dil_4"))
    if set(rows) != expected:
        raise ValueError("tier_item_set_mismatch")
    rows = {
        key: value
        for key, value in rows.items()
        if key not in ("dis_8", "dis_9") and (key != "dil_4" or key in library_items)
    }
    for value in rows.values():
        if (
            set(value) != {"tier", "guess"}
            or value["tier"] not in POINTS
            or type(value["guess"]) is not bool
        ):
            raise ValueError("invalid_starting_tier")
    return rows
