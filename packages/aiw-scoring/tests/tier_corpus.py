"""Synthetic calibration inputs and ordered legacy outcomes; no saved runs."""

import json
from collections.abc import Mapping

from aiw_scoring.rubric import load_rubric


def ordered(value):
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            return [[list(key), ordered(child)] for key, child in value.items()]
        return {key: ordered(child) for key, child in value.items()}
    if isinstance(value, (tuple, list)):
        return [ordered(child) for child in value]
    return value


def outcome(function):
    try:
        value = function()
    except Exception as exc:
        return json.dumps(
            dict(
                refusal=dict(
                    type={"TierError": "RescoreError"}.get(type(exc).__name__, type(exc).__name__),
                    code=str(exc),
                )
            )
        )
    return json.dumps(dict(output=ordered(value)))


def calibration(n=20, goal_yes=0):
    spec = load_rubric()
    pending = set(spec.specification["calibration"]["stages"][2]["items"])
    initial = spec.specification["calibration"]["initial_tiers"]
    rows = {
        item: dict(tier="pending" if item in pending else "hard", guess=item in pending)
        for item in initial
    }
    sessions = [str(i) for i in range(n)]
    cells = {}
    dimensions = ("delegation", "description", "discernment", "diligence")
    for run in ("d11-r1", "d11-r2", "d11-r3"):
        cells[run] = {}
        for index, sid in enumerate(sessions):
            for dim in dimensions:
                statuses = {
                    item: "yes" if item != "des_2" or index < goal_yes else "no"
                    for item in initial
                    if item in pending and item.startswith(dim[:3] + "_")
                }
                cells[run][sid, dim] = dict(
                    item_statuses=statuses,
                    items=[dict(id=item, status=status) for item, status in statuses.items()],
                )
    return rows, cells, sessions
