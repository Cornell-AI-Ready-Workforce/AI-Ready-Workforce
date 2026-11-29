"""Study 1 tier calibration (L401) and draft 11 point levels (L434)."""

from collections.abc import Mapping
from copy import deepcopy

from aiw_scoring.errors import RescoreError

POINTS = {"easy": 1, "medium": 2, "hard": 3}
# Historical evaluation metadata; these cutoffs no longer determine levels.
LEVEL_3_MIN_SCORE = 0.20
LEVEL_4_MIN_SCORE = 0.35
LEVEL_5_MIN_SCORE = 0.50
LEVEL_3_MIN_POINTS = 3
LEVEL_4_MIN_POINTS = 6
LEVEL_5_MIN_POINTS = 9
EASY_MIN_SHARE = 0.50
MEDIUM_MIN_SHARE = 0.15
STATUSES = ("yes", "no", "not_applicable", "cannot_assess")


def tiers_from_shares(
    shares: Mapping[str, float],
    overrides: Mapping[str, str] | None = None,
    *,
    library_items=(),
    starting_tiers=None,
) -> dict[str, dict]:
    """Update the complete starting table, retaining guesses without measured shares."""
    from aiw_scoring.step_tiers_v6 import load_tiers

    overrides = overrides or {}
    tiers = (
        load_tiers(library_items=set(library_items) | shares.keys() | overrides.keys())
        if starting_tiers is None
        else deepcopy(starting_tiers)
    )
    for item_id, tier in overrides.items():
        if not isinstance(tier, str) or tier not in POINTS:
            raise RescoreError(
                f"tier_levels_invalid_override: {item_id}; expected easy, medium or hard"
            )
    for item_id in shares.keys() | overrides.keys():
        if item_id not in tiers:
            raise RescoreError(f"tier_levels_unknown_item: {item_id}")
    for item_id, share in shares.items():
        if type(share) not in (int, float) or not 0 <= share <= 1:
            raise RescoreError(
                f"tier_levels_invalid_share: {item_id}; expected a share from 0 to 1"
            )
        tier = (
            "easy" if share >= EASY_MIN_SHARE else "medium" if share >= MEDIUM_MIN_SHARE else "hard"
        )
        tiers[item_id] = dict(tier=overrides.get(item_id, tier), guess=False)
    for item_id, tier in overrides.items():
        tiers[item_id]["tier"] = tier
    return tiers


def derive_level(
    items: list[dict[str, str]],
    floor: bool | str | None,
    faults: Mapping[str, bool | str],
    leak: bool | str,
) -> dict:
    """Score one dimension; unresolved items count as no in the returned score.

    Reasons are ``floor`` or ``band``, then any ``hard_item_missing``, fault
    names, and ``leak_cap`` that apply. The leak reason requires a level change.
    Lower bounds use one evaluation with every unknown set to its other value.
    """
    for value in (floor, leak, *faults.values()):
        if value is not None and type(value) is not bool and value != "cannot_assess":
            raise RescoreError("tier_levels_invalid_gate")
    if leak is None or any(value is None for value in faults.values()):
        raise RescoreError("tier_levels_invalid_gate")
    earned = possible = unresolved = 0
    hard_yes = hard_unresolved = False
    for item in items:
        if item.get("kind") == "graded":
            total, passed, unknown = (
                item[k] for k in ("points_possible", "points_earned", "points_unknown")
            )
            tier = item["hard_tier"]
            if tier not in POINTS:
                raise RescoreError("tier_levels_invalid_tier")
            if (
                any(type(n) is not int for n in (total, passed, unknown))
                or total != 3
                or min(passed, unknown) < 0
                or passed + unknown > total
            ):
                raise RescoreError("tier_levels_invalid_graded_points")
            possible += total
            earned += passed
            unresolved += unknown
            hard_yes |= tier == "hard" and passed == total
            hard_unresolved |= tier == "hard" and passed + unknown == total
            continue
        tier, status = item["tier"], item["status"]
        if not isinstance(tier, str) or tier not in POINTS:
            raise RescoreError("tier_levels_invalid_tier")
        if status not in STATUSES:
            raise RescoreError("tier_levels_invalid_status")
        if status == "not_applicable":
            continue
        points = POINTS[tier]
        possible += points
        if status == "yes":
            earned += points
            hard_yes |= tier == "hard"
        elif status == "cannot_assess":
            unresolved += points
            hard_unresolved |= tier == "hard"
    score = earned / possible if possible else 0.0
    unknown_fault = any(value == "cannot_assess" for value in faults.values())
    level, reasons = _level(
        earned,
        hard_yes,
        False if floor == "cannot_assess" else floor,
        {name: value is True for name, value in faults.items()},
        leak is True or leak == "cannot_assess",
        unknown_fault,
    )
    upper_level, _ = _level(
        earned + unresolved,
        hard_yes or hard_unresolved,
        True if floor == "cannot_assess" else floor,
        {name: value is True for name, value in faults.items()},
        leak is True,
    )
    if upper_level > level:
        if floor == "cannot_assess":
            reasons.append("floor_unknown")
        if unknown_fault:
            reasons.append("fault_unknown")
        if leak == "cannot_assess":
            reasons.append("leak_unknown")
    return dict(
        level=level,
        score=score,
        earned=earned,
        possible=possible,
        lower_bound=upper_level > level,
        reasons=reasons,
    )


def _level(points, hard_yes, floor, faults, leak, unknown_fault=False):
    if floor is False:
        level, reasons = 1, ["floor"]
    else:
        reasons = ["band"]
        if points == 0:
            level = 1
        elif points < LEVEL_3_MIN_POINTS:
            level = 2
        elif points < LEVEL_4_MIN_POINTS:
            level = 3
        elif points < LEVEL_5_MIN_POINTS:
            level = 4
        else:
            blocking_faults = sorted(name for name, present in faults.items() if present)
            if not hard_yes:
                reasons.append("hard_item_missing")
            reasons.extend(blocking_faults)
            level = 5 if hard_yes and not blocking_faults and not unknown_fault else 4
    if leak and level > 3:
        level = 3
        reasons.append("leak_cap")
    return level, reasons
