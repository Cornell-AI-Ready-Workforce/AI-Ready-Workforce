"""Text-free accepted decisions and deterministic level replay for local experiments."""

import math
import re

from aiw_scoring.evidence_derivation import scoring_faults
from aiw_scoring.judge_checkpoint import checkpoint_digest
from aiw_scoring.levels import STATUSES, derive_level
from aiw_scoring.rubric import DIMENSIONS
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.score_versions_chunks import dimension_record, item_names

VERSION = 1
OUTPUTS = frozenset({"level", "score", "earned", "possible", "yes", "medium_or_hard", "hard",
                     "lower_bound", "reasons"})
FIELDS = frozenset({"version", "dimension", "assets", "calculation", "record", "gates", "expected"})
CALCULATION = frozenset({"items", "floor", "faults", "leak", "tiers"})
ACT = re.compile(r"(?:[A-Z][0-9]+|S)")
TIERS = frozenset({"easy", "medium", "hard"})


def _invalid():
    raise ValueError("diagnostic_decision_invalid")


def _assets(rubric):
    return dict(rubric_sha256=rubric.sha256,
                specification_sha256=checkpoint_digest(thaw(rubric.specification)),
                tiers_sha256=checkpoint_digest(thaw(rubric.tiers)))


def _gate(value, *, nullable=False):
    if type(value) is bool or value == "cannot_assess" or (value is None and nullable):
        return value
    _invalid()


def _acts(values, allowed):
    if not isinstance(values, list) or any(
        not isinstance(value, str) or not ACT.fullmatch(value) or (allowed is not None and value not in allowed)
        for value in values
    ):
        _invalid()
    return list(values)


def _items(values, rubric, dimension, allowed_acts, *, strict):
    definitions = {row["id"]: row for row in rubric.specification["items"] if row["dimension"] == dimension}
    if not isinstance(values, list):
        _invalid()
    result, seen = [], set()
    for item in values:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            _invalid()
        name = item["id"]
        if name not in definitions or name in seen:
            _invalid()
        seen.add(name)
        definition = definitions[name]
        row = dict(id=name, acts=_acts(item.get("acts"), allowed_acts))
        if definition["kind"] == "graded":
            steps = item.get("steps")
            expected = {step["id"] for step in definition["reduce"]["steps"]}
            if (item.get("kind") != "graded" or not isinstance(steps, dict) or set(steps) != expected
                    or any(value not in STATUSES for value in steps.values())
                    or item.get("hard_tier") not in TIERS
                    or any(type(item.get(key)) is not int or item[key] < 0
                           for key in ("points_possible", "points_earned", "points_unknown"))):
                _invalid()
            row.update(kind="graded", steps=dict(steps), hard_tier=item["hard_tier"],
                       **{key: item[key] for key in ("points_possible", "points_earned", "points_unknown")})
        else:
            if item.get("status") not in STATUSES or item.get("tier") not in TIERS:
                _invalid()
            row.update(status=item["status"], tier=item["tier"])
        if strict and item.keys() != row.keys():
            _invalid()
        result.append(row)
    return result


def _gates(values, rubric, dimension, allowed_acts, *, strict):
    names = {row["id"] for row in rubric.specification["gates"] if row["dimension"] == dimension}
    if not isinstance(values, dict) or values.keys() - names:
        _invalid()
    result = {}
    for name, value in values.items():
        if not isinstance(value, dict) or value.get("status") not in STATUSES:
            _invalid()
        if strict and value.keys() != {"status", "acts"}:
            _invalid()
        result[name] = dict(status=value["status"], acts=_acts(value.get("acts"), allowed_acts))
    return result


def _expected(value, rubric):
    if not isinstance(value, dict) or value.keys() != OUTPUTS:
        _invalid()
    counts = ("level", "earned", "possible", "yes", "medium_or_hard", "hard")
    reasons = {"band", "floor", "hard_item_missing", "leak_cap", "floor_unknown", "fault_unknown", "leak_unknown"}
    reasons.update(row["id"] for row in rubric.specification["gates"])
    if (any(type(value[key]) is not int or value[key] < 0 for key in counts)
            or not 1 <= value["level"] <= 5 or type(value["lower_bound"]) is not bool
            or type(value["score"]) not in (int, float) or not math.isfinite(value["score"])
            or not isinstance(value["reasons"], list) or any(row not in reasons for row in value["reasons"])):
        _invalid()
    return {**value, "reasons": list(value["reasons"])}


def capture_decision(dimension, cell, *, rubric, prepared, facts):
    """Capture only after engine acceptance. Candidate text and raw annotations are never copied.

    ``facts`` shares the harness callback contract; no facts prose is retained. Asset
    digests bind the supplied compiled rubric; the harness retains its source files.
    """
    if dimension not in DIMENSIONS:
        _invalid()
    allowed = {row["id"] for row in prepared.parsed["trace"]}
    try:
        names = item_names(rubric)[dimension]
        calculation = dict(items=_items(cell["items"], rubric, dimension, allowed, strict=False),
                           floor=_gate(cell["floor"], nullable=True), leak=_gate(cell["leak"]),
                           faults={key: _gate(value) for key, value in scoring_faults(rubric, cell).items()},
                           tiers=thaw(rubric.tiers))
        if calculation["faults"].keys() - names:
            _invalid()
        snapshot = dict(version=VERSION, dimension=dimension, assets=_assets(rubric), calculation=calculation,
                        record=dimension_record(cell, names),
                        gates=_gates(cell["gates"], rubric, dimension, allowed, strict=False),
                        expected=_expected({key: cell[key] for key in OUTPUTS}, rubric))
        # Exercise the same replay admission before the caller writes any bytes.
        replay_decision(snapshot, rubric=rubric)
        return snapshot
    except (KeyError, TypeError, AttributeError):
        raise ValueError("diagnostic_decision_invalid") from None


def replay_decision(snapshot, *, rubric):
    """Recalculate from structural inputs. Stored outputs are comparison targets only."""
    if not isinstance(snapshot, dict) or snapshot.keys() != FIELDS or snapshot.get("version") != VERSION:
        _invalid()
    dimension = snapshot["dimension"]
    if dimension not in DIMENSIONS:
        _invalid()
    if snapshot["assets"] != _assets(rubric):
        raise ValueError("diagnostic_decision_assets_mismatch")
    try:
        inputs = snapshot["calculation"]
        if not isinstance(inputs, dict) or inputs.keys() != CALCULATION:
            _invalid()
        if inputs["tiers"] != thaw(rubric.tiers):
            raise ValueError("diagnostic_decision_assets_mismatch")
        names = item_names(rubric)[dimension]
        faults = inputs["faults"]
        if not isinstance(faults, dict) or faults.keys() - names:
            _invalid()
        items = _items(inputs["items"], rubric, dimension, None, strict=True)
        _gates(snapshot["gates"], rubric, dimension, None, strict=True)
        record = dimension_record(snapshot["record"], names)
        if record != snapshot["record"]:
            _invalid()
        expected = _expected(snapshot["expected"], rubric)
        calculated = derive_level(rubric, items, _gate(inputs["floor"], nullable=True),
                                  {key: _gate(value) for key, value in faults.items()}, _gate(inputs["leak"]),
                                  dimension=dimension, tiers=inputs["tiers"])
        differences = _diff(expected, calculated)
        differences += _diff({key: record[key] for key in calculated.keys() & record.keys()},
                             {key: calculated[key] for key in calculated.keys() & record.keys()}, ["record"])
        return dict(calculated=calculated, expected=expected, matches=not differences, differences=differences)
    except (KeyError, TypeError, AttributeError):
        raise ValueError("diagnostic_decision_invalid") from None


def _diff(before, after, path=None):
    path = [] if path is None else path
    if before == after:
        return []
    if isinstance(before, dict) and isinstance(after, dict):
        return [row for key in sorted(before.keys() | after.keys())
                for row in _diff(before.get(key), after.get(key), [*path, key])]
    # Items use semantic IDs in the report; differing list positions do not rename decisions.
    if path == ["calculation", "items"]:
        return _diff({row["id"]: row for row in before}, {row["id"]: row for row in after}, path)
    return [dict(path=path, before=before, after=after)]


def compare_decisions(before, after):
    """Locate structural decision changes for two captures of the same dimension and rubric."""
    if before["dimension"] != after["dimension"] or before["assets"] != after["assets"]:
        raise ValueError("diagnostic_decision_comparison_mismatch")
    return _diff(before, after)
