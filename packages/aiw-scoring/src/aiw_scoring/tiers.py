"""Rubric-driven tier validation, session-majority calibration and retiering."""

import re
from collections import Counter
from copy import deepcopy

from aiw_scoring.evidence_derivation import scoring_faults
from aiw_scoring.levels import derive_level
from aiw_scoring.library_triggers import trigger_on


class TierError(ValueError):
    """Calibration refusal carrying the legacy tier-level error code."""


def tier_ids(spec):
    return set(spec.specification["calibration"]["initial_tiers"])


def pending_ids(spec):
    return frozenset(
        item
        for stage in spec.specification["calibration"]["stages"]
        if stage["id"] == "B"
        for item in stage["items"]
    )


def validate_tiers(spec, rows, *, allow_pending=False, named=frozenset()):
    """``named``: the derivation's own item ids, which may be <dim>_<name> (L537)."""
    if spec.base is not None and rows != {key: dict(value) for key, value in spec.tiers.items()}:
        raise TierError("frozen_derivation_tiers")
    retired = set(spec.specification["migrations"]["retired_ids"])
    if not isinstance(rows, dict) or not rows or set(rows) & retired:
        raise ValueError("draft11_tiers_items_invalid")
    prefixes = {row["dimension"][:3] for row in spec.specification["items"]}
    pattern = "(?:" + "|".join(sorted(prefixes)) + r")_\d+"
    # Engine ids are <dim>_<number>. Only a derivation's own items may be <dim>_<name>; a
    # compiled derivation carries them.
    named_pattern = "(?:" + "|".join(sorted(prefixes)) + r")_[a-z][a-z0-9_]*"
    if spec.base is not None:
        named = {row["id"] for row in spec.specification["derivation"]["items"]}
    pending = pending_ids(spec)
    for key, row in rows.items():
        if (
            not (re.fullmatch(pattern, key) or (key in named and re.fullmatch(named_pattern, key)))
            or not isinstance(row, dict)
            or set(row) != {"tier", "guess"}
            or row["tier"] not in (*spec.specification["level_rule"]["weights"], "pending")
            or type(row["guess"]) is not bool
        ):
            raise ValueError(f"draft11_tier_invalid: {key}")
        if row["tier"] == "pending":
            if key not in pending or not row["guess"]:
                raise ValueError(f"draft11_pending_item_invalid: {key}")
            if not allow_pending:
                raise ValueError("draft11_pending_tiers")


def historical_tiers(spec):
    """Return mutable rows from the historical bytes authenticated at compilation."""
    return {item: dict(row) for item, row in spec.historical_tiers.items()}


def _conditional(spec):
    return {row["id"] for row in spec.specification["items"]
            if not trigger_on(row["activation"], {})}


def starting_tiers(spec, active=()):
    if spec.base is not None:
        raise TierError("frozen_derivation_tiers")
    rows = historical_tiers(spec)
    omitted = {
        step["id"]
        for item in spec.specification["items"]
        if item["kind"] == "graded"
        for step in item["reduce"]["steps"]
        if step["id"] != item["hard_gate"]["tier_ref"]
    }
    conditional = _conditional(spec)
    return {
        key: row
        for key, row in rows.items()
        if key not in omitted and (key not in conditional or key in active)
    }


def _tier(spec, share):
    cutoffs = spec.specification["calibration"]["thresholds"]
    return (
        "easy" if share >= cutoffs["easy"] else "medium" if share >= cutoffs["medium"] else "hard"
    )


def tiers_from_shares(spec, shares, overrides=None, *, library_items=(), starting=None):
    if spec.base is not None:
        raise TierError("frozen_derivation_tiers")
    overrides = overrides or {}
    rows = (
        starting_tiers(spec, set(library_items) | shares.keys() | overrides.keys())
        if starting is None
        else deepcopy(starting)
    )
    for item, tier in overrides.items():
        if not isinstance(tier, str) or tier not in spec.specification["level_rule"]["weights"]:
            raise TierError(f"tier_levels_invalid_override: {item}; expected easy, medium or hard")
    for item in shares.keys() | overrides.keys():
        if item not in rows:
            raise TierError(f"tier_levels_unknown_item: {item}")
    for item, share in shares.items():
        if type(share) not in (int, float) or not 0 <= share <= 1:
            raise TierError(f"tier_levels_invalid_share: {item}; expected a share from 0 to 1")
        rows[item] = dict(tier=overrides.get(item, _tier(spec, share)), guess=False)
    for item, tier in overrides.items():
        rows[item]["tier"] = tier
    return rows


def compute_tiers(spec, runs, cells, sessions, overrides=None, *, item_ids=None, starting=None):
    conditional = _conditional(spec)
    active = {
        row["id"]
        for run in runs
        for cell in cells[run].values()
        for row in cell["items"]
        if row["id"] in conditional
    }
    start = deepcopy(starting) if starting is not None else starting_tiers(spec, active)
    dimensions = list(dict.fromkeys(row["dimension"] for row in spec.specification["items"]))
    shares, detail = {}, {}
    excluded = set(spec.specification["calibration"]["excluded"])
    for dimension in dimensions:
        ids = [
            key for key in start if key.startswith(dimension[:3] + "_") and key not in conditional
        ]
        ids.extend(sorted(item for item in active if item.startswith(dimension[:3] + "_")))
        if item_ids is not None:
            ids = list(item_ids.get(dimension, ()))
        for item in ids:
            counts = Counter()
            for sid in sessions:
                votes = [
                    cells[run][sid, dimension]["item_statuses"].get(item)
                    for run in runs
                    if (sid, dimension) in cells[run]
                ]
                votes = [value for value in votes if value is not None]
                if votes:
                    top, count = Counter(votes).most_common(1)[0]
                    counts[top if count * 2 > len(votes) else "split"] += 1
            applicable = sum(
                counts[status]
                for status in ("yes", "no", "not_applicable", "cannot_assess", "split")
                if status not in excluded
            )
            share = counts["yes"] / applicable if applicable and item not in active else None
            alt_n = applicable + counts["cannot_assess"]
            alt = counts["yes"] / alt_n if alt_n and item not in active else None
            detail[item] = dict(
                dimension=dimension,
                share=share,
                share_with_cannot_assess=alt,
                **{
                    key: counts[key]
                    for key in ("yes", "no", "not_applicable", "cannot_assess", "split")
                },
            )
            if share is not None:
                shares[item] = share
    rows = tiers_from_shares(spec, shares, overrides, library_items=active, starting=starting)
    for item, row in detail.items():
        row.update(
            start_tier=start[item]["tier"],
            start_guess=start[item]["guess"],
            tier=rows[item]["tier"],
            measured=item in shares,
        )
        if row["share_with_cannot_assess"] is not None:
            row["tier_if_cannot_assess_counted"] = _tier(spec, row["share_with_cannot_assess"])
    return rows, detail


def retier(spec, cell, rows):
    # A bound rubric allows the revision its scenario binding names; load_rubric already
    # refuses a rubric revision the binding does not name (binding_revision_mismatch).
    binding = spec.binding
    allowed = (
        spec.specification["revision"]
        if binding is None
        else binding.specification["rubric_revision"]
    )
    if cell.get("scorer") != allowed:
        raise ValueError("tiers_cell_scorer_mismatch")
    result = deepcopy(cell)
    validate_tiers(spec, rows)
    removed = spec.specification["calibration"]["removal"]["item"]
    if removed not in rows:
        result["items"] = [item for item in result["items"] if item["id"] != removed]
        result["item_statuses"].pop(removed, None)
    definitions = {row["id"]: row for row in spec.specification["items"]}
    for item in result["items"]:
        if item.get("kind") == "graded":
            item["hard_tier"] = rows[definitions[item["id"]]["hard_gate"]["tier_ref"]]["tier"]
        else:
            item.update(rows[item["id"]])
    result.update(
        derive_level(
            spec,
            result["items"],
            result["floor"],
            scoring_faults(spec, result),
            result["leak"],
            tiers=rows,
        )
    )
    return result
