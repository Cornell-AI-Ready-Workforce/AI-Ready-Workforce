"""Ordered comparisons with a text-free, bounded-string mismatch representation."""

import json
import math
import re
from typing import NamedTuple

from aiw_scoring.step_derive import DIMENSIONS


class Vocabulary(NamedTuple):
    paths: frozenset[str]
    values: frozenset[str]


def ordered(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def differences(left, right, path=()):
    """Keep mapping order observable, including otherwise equal mappings."""
    if type(left) is not type(right):
        yield path, left, right
    elif isinstance(left, dict):
        if list(left) != list(right):
            yield (*path, "$keys"), list(left), list(right)
        for key in left:
            if key in right:
                yield from differences(left[key], right[key], (*path, key))
        for key in [
            *(key for key in left if key not in right),
            *(key for key in right if key not in left),
        ]:
            yield (*path, key), left.get(key), right.get(key)
    elif isinstance(left, list):
        if len(left) != len(right):
            yield (*path, "$length"), len(left), len(right)
        for index, (a, b) in enumerate(zip(left, right, strict=False)):
            yield from differences(a, b, (*path, index))
    elif left != right:
        yield path, left, right


def safe_names(spec):
    """Schema keys and closed enums are trusted vocabulary, never answer strings."""
    names = {"$keys", "$length", "$", "validation", "derive", "output", "refusal"}
    values = set()

    def visit(value):
        if isinstance(value, dict):
            names.update(key for key in value if len(key) <= 64)
            if isinstance(value.get("enum"), list):
                values.update(v for v in value["enum"] if isinstance(v, str) and len(v) <= 64)
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    for raw in spec.templates.values():
        try:
            visit(json.loads(raw))
        except ValueError, UnicodeError:
            pass
    for section in ("items", "gates", "records"):
        for row in spec.specification[section]:
            names.add(row["id"])
            values.add(row["id"])
            names.update(row.get("fields", ()))
    names.update(spec.specification["sources"])
    values.update(spec.specification["sources"])
    names.update(DIMENSIONS)
    names.update(
        "level score earned possible lower_bound reasons items item_statuses floor faults leak "
        "gates cannot_assess raw_answer joined_answer record code_facts status acts kind tier "
        "guess steps points_possible points_earned points_unknown hard_tier reason_codes "
        "marker_adjustments code_unknown_reasons class code field error pending_tiers band "
        "hard_item_missing floor_unknown fault_unknown leak_unknown leak_cap yes no "
        "cannot_assess not_applicable easy medium hard pending unknown open true false "
        "dimensions adopt C1 C2 C3 C4 ValueError KeyError MarkerCorrectionError RescoreError "
        "scorer steps_version draft_11 context expected tiers stage_a stage_b".split()
    )
    names.update(
        "source runs C3_reference n mean per_run limit ladder pass_ exact_only ci95 words "
        "draft11 weighted_minimum margin_n minimum_reported_only minimum_1_of_44 "
        "historical_ladder_panel unavailable spread_panel spread_other lower_bounds "
        "ladder_repeat raw_agreement weighted_kappa pairs n_pairs n_cells minimum maximum "
        "exact within_one spread agreement kappa count lower upper paired_n resolved "
        "weighted_kappa_per_run weighted_kappa_pairs weighted_kappa_paired_n "
        "sessions panel_sessions other level_rule name thresholds searched tier_source "
        "cutoff_occupancy item_repeat items_vs_panel hand_edits library_sessions subanswer_values "
        "run session_id dimension item n level_pairs flips repeat matches mismatches "
        "both_yes both_no share guess measured support support_yes support_no "
        "effects edits improving_share dil_8_repeat frozen_tiers frozen_level calibration "
        "panel_levels "
        "stage_a_tiers stage_b_tiers detail unchanged changed goal_rule pending "
        "share_with_cannot_assess start_tier start_guess tier_if_cannot_assess_counted "
        "removed threshold share split excluded panel_yes panel_no split_rate "
        "agreement_pass kappa_pass reference ZeroDivisionError TypeError RuntimeError".split()
    )
    values.update(
        "yes no cannot_assess not_applicable easy medium hard pending unknown open "
        "binary graded pending_tiers hard_item_missing floor_unknown fault_unknown "
        "leak_unknown leak_cap band ValueError KeyError MarkerCorrectionError RescoreError "
        "ZeroDivisionError TypeError RuntimeError draft_11".split()
    )
    return Vocabulary(
        frozenset(name for name in names | values if isinstance(name, str) and len(name) <= 64),
        frozenset(values),
    )


def safe_value(value, names):
    if value is None or type(value) in (bool, int):
        return True, value
    if type(value) is float and math.isfinite(value):
        return True, value
    if isinstance(value, str) and len(value) <= 64:
        if value in names.values or re.fullmatch(
            r"(?:des|del|dis|dil)_\d+(?:_\d+)?|[MARFDSXC]\d*", value
        ):
            return True, value
    return False, None


def mismatch_rows(cell_id, left, right, names, *, prefix=()):
    """Never expose arbitrary mapping keys, exception messages, notes or evidence."""
    for path, a, b in differences(left, right, prefix):
        safe_path = [
            key if type(key) is int or key in names.paths else f"@{index}"
            for index, key in enumerate(path)
        ]
        row = dict(cell_id=cell_id, field_path=safe_path)
        for label, value in (("legacy", a), ("engine", b)):
            allowed, encoded = safe_value(value, names)
            if path[-1:] == ("code",) and "refusal" in path and isinstance(value, str):
                allowed, encoded = bool(re.fullmatch(r"[a-z0-9_]{1,64}", value)), value
            if isinstance(value, str) and (
                path[-1:] in (("note",), ("quote",), ("text",), ("body",), ("content",))
                or (path[-1:] == ("reason",) and "flag" in path)
            ):
                allowed = False
            if allowed:
                row[label] = encoded
        yield row
