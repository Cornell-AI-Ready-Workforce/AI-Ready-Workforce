"""Rubric-driven levels, conservative unknowns and ordered reason codes.

The rubric names the level rule: L434 point bands or L521 yes counts with tier gates.
Each gate's effect decides whether its fault blocks level 5 (block_level_5) or is
reported only (information).
"""

STATUSES = ("yes", "no", "not_applicable", "cannot_assess")
COUNT_FIELDS = ("yes", "medium_or_hard", "hard")
# L521 has no level_5 switches: no hard-pass rule apart from the band gates, and a
# blocking fault, known or unknown (the conservative pair), blocks level 5.
COUNT_LEVEL_5 = dict(require_hard_pass=False, block_on_fault=True, block_on_unknown_fault=True)


class LevelError(ValueError):
    """Invalid point or gate input; the message uses the legacy error code."""


def _totals(spec, items):
    policy = spec.specification["level_rule"]
    weights = policy["weights"]
    definitions = {row["id"]: row for row in spec.specification["items"]}
    earned = possible = unresolved = 0
    hard_yes = hard_unknown = False
    for item in items:
        if item.get("kind") == "graded":
            row = definitions[item["id"]]
            total, passed, unknown = (
                item[key] for key in ("points_possible", "points_earned", "points_unknown")
            )
            tier = item["hard_tier"]
            if tier not in weights:
                raise LevelError("tier_levels_invalid_tier")
            if (
                any(type(value) is not int for value in (total, passed, unknown))
                or total != row["reduce"]["points_possible"]
                or min(passed, unknown) < 0
                or passed + unknown > total
            ):
                raise LevelError("tier_levels_invalid_graded_points")
            possible += total
            earned += passed
            unresolved += unknown
            complete = (
                policy["rule"] == "L434"
                and policy["level_5"]["graded_requires_all_points"]
                and row["hard_gate"]["requires_all_points"]
            )
            hard_yes |= tier == "hard" and (passed == total if complete else passed > 0)
            hard_unknown |= tier == "hard" and (
                passed + unknown == total if complete else passed + unknown > 0
            )
            continue
        tier, status = item["tier"], item["status"]
        if not isinstance(tier, str) or tier not in weights:
            raise LevelError("tier_levels_invalid_tier")
        if status not in STATUSES:
            raise LevelError("tier_levels_invalid_status")
        if status == "not_applicable":
            continue
        points = weights[tier]
        possible += points
        if status == "yes":
            earned += points
            hard_yes |= tier == "hard"
        elif status == "cannot_assess":
            unresolved += points
            hard_unknown |= tier == "hard"
    return earned, possible, unresolved, hard_yes, hard_unknown


def _counts(spec, items, tiers):
    """L521 (yes, medium_or_hard, hard): cannot_assess as no (lower), then as yes (upper).

    A graded item counts as its steps, each with its own tier. Call after _totals,
    which checks the binary item tiers and statuses.
    """
    weights = spec.specification["level_rule"]["weights"]
    definitions = {row["id"]: row for row in spec.specification["items"]}
    rows = []
    for item in items:
        if item.get("kind") != "graded":
            rows.append((item["tier"], item["status"]))
            continue
        steps = item.get("steps")
        expected = {step["id"] for step in definitions[item["id"]]["reduce"]["steps"]}
        if not isinstance(steps, dict) or set(steps) != expected:
            raise LevelError("tier_levels_invalid_graded_steps")
        for step, status in steps.items():
            tier = tiers[step]["tier"] if step in tiers else None
            if not isinstance(tier, str) or tier not in weights:
                raise LevelError("tier_levels_invalid_tier")
            if status not in STATUSES:
                raise LevelError("tier_levels_invalid_status")
            rows.append((tier, status))
    lower, upper = [0, 0, 0], [0, 0, 0]
    for tier, status in rows:
        if status == "yes":
            targets = (lower, upper)
        elif status == "cannot_assess":
            targets = (upper,)
        else:
            continue
        for counts in targets:
            counts[0] += 1
            counts[1] += tier in ("medium", "hard")
            counts[2] += tier == "hard"
    return tuple(lower), tuple(upper)


def _band(policy, points, counts):
    if policy["rule"] == "L434":
        return max(
            (row for row in policy["bands"] if points >= row["min_points"]),
            key=lambda row: row["min_points"],
        )["level"]
    yes, medium_or_hard, hard = counts
    return max(
        row["level"]
        for row in policy["bands"]
        if yes >= row["min_yes"]
        and medium_or_hard >= row["min_medium_or_hard"]
        and hard >= row["min_hard"]
    )


def _level(policy, points, counts, hard_yes, floor, faults, leak, unknown_fault, cap):
    if floor is False:
        level, reasons = policy["floor"]["failed_level"], ["floor"]
    else:
        level, reasons = _band(policy, points, counts), ["band"]
        top = max(row["level"] for row in policy["bands"])
        if level == top:
            rule = policy["level_5"] if policy["rule"] == "L434" else COUNT_LEVEL_5
            missing = rule["require_hard_pass"] and not hard_yes
            blocking = (
                sorted(name for name, value in faults.items() if value)
                if rule["block_on_fault"]
                else []
            )
            if missing:
                reasons.append("hard_item_missing")
            reasons.extend(blocking)
            if missing or blocking or (rule["block_on_unknown_fault"] and unknown_fault):
                level = max(row["level"] for row in policy["bands"] if row["level"] < top)
    if leak and level > cap:
        level = cap
        reasons.append("leak_cap")
    return level, reasons


def fault_effects(spec):
    """Gate id -> effect kind: block_level_5, information or cap_level."""
    return {row["id"]: row["effect"]["kind"] for row in spec.specification["gates"]}


def derive_level(spec, items, floor, faults, leak, *, dimension=None, tiers=None):
    """Return the lower score and whether one joint optimistic outcome is higher.

    Each fault must be a block_level_5 or information gate of the rubric. Only the
    block_level_5 faults block level 5, and only their unknown values block the lower
    level. ``tiers`` (default: the rubric tiers) gives the L521 graded step tiers.
    """
    for value in (floor, leak, *faults.values()):
        if value is not None and type(value) is not bool and value != "cannot_assess":
            raise LevelError("tier_levels_invalid_gate")
    if leak is None or any(value is None for value in faults.values()):
        raise LevelError("tier_levels_invalid_gate")
    effects = fault_effects(spec)
    if any(effects.get(name) not in ("block_level_5", "information") for name in faults):
        raise LevelError("tier_levels_invalid_gate")
    blocking = {name: value for name, value in faults.items() if effects[name] == "block_level_5"}
    policy = spec.specification["level_rule"]
    cap = min(
        (
            row["effect"]["maximum"]
            for row in spec.specification["gates"]
            if row["effect"]["kind"] == "cap_level"
            and (dimension is None or row["dimension"] == dimension)
        ),
        default=float("inf"),
    )
    earned, possible, unresolved, hard_yes, hard_unknown = _totals(spec, items)
    counted = policy["rule"] == "L521"
    low = high = None
    if counted:
        low, high = _counts(spec, items, spec.tiers if tiers is None else tiers)
    unknown_fault = any(value == "cannot_assess" for value in blocking.values())
    known_faults = {name: value is True for name, value in blocking.items()}
    level, reasons = _level(
        policy,
        earned,
        low,
        hard_yes,
        False if floor == "cannot_assess" else floor,
        known_faults,
        leak is True or leak == "cannot_assess",
        unknown_fault,
        cap,
    )
    upper, _ = _level(
        policy,
        earned + unresolved,
        high,
        hard_yes or hard_unknown,
        True if floor == "cannot_assess" else floor,
        known_faults,
        leak is True,
        False,
        cap,
    )
    if upper > level:
        if floor == "cannot_assess":
            reasons.append("floor_unknown")
        if unknown_fault:
            reasons.append("fault_unknown")
        if leak == "cannot_assess":
            reasons.append("leak_unknown")
    return dict(
        level=level,
        score=earned / possible if possible else 0.0,
        earned=earned,
        possible=possible,
        **(dict(zip(COUNT_FIELDS, low, strict=True)) if counted else {}),
        lower_bound=upper > level,
        reasons=reasons,
    )
