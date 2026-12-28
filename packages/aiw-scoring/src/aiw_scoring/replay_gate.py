"""Compare one table of levels with three baseline tables of the same sessions; no model call.

A level table is a CSV file with the columns session_id, dimension and level, one row for each
session and skill. Other columns are ignored.

A baseline is a folder with three level tables and baseline.json:

    {"tables": ["a.csv", "b.csv", "c.csv"],
     "limits": {"changed_levels": 0.1, "largest_skill_shift": 0.1,
                "skill_shift": {"delegation": 0.1, "description": 0.1,
                                "discernment": 0.1, "diligence": 0.1}}}

The limits describe the repeat noise of these three tables on these sessions, so they live with
the tables. Session ids and levels are private: keep the folder outside this repository.
"""

import csv
import io
import json
import math
from itertools import combinations
from pathlib import Path

from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS

COLUMNS = ("session_id", "dimension", "level")
LEVELS = ("1", "2", "3", "4", "5")


class ReplayGateRefusal(ValueError):
    """A fixed code, with a file name where that helps; never a session id or a level."""


def _read(path):
    try:
        return path.read_bytes()
    except OSError:
        raise ReplayGateRefusal(f"replay_gate_file_unreadable: {path.name}") from None


def _levels(raw, name):
    """{(session id, skill): level} of one level table."""
    try:
        rows = csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""))
    except UnicodeDecodeError:
        raise ReplayGateRefusal(f"replay_gate_file_unreadable: {name}") from None
    if not set(COLUMNS) <= set(rows.fieldnames or ()):
        raise ReplayGateRefusal(f"replay_gate_column_missing: {name}")
    levels = {}
    for row in rows:
        session, skill, level = (row[column] for column in COLUMNS)
        if level not in LEVELS:
            raise ReplayGateRefusal(f"replay_gate_level_invalid: {name}")
        if (session, skill) in levels:
            raise ReplayGateRefusal(f"replay_gate_cell_repeated: {name}")
        levels[session, skill] = int(level)
    return levels


def _limits(value):
    try:
        limits = dict(
            changed_levels=value["changed_levels"],
            largest_skill_shift=value["largest_skill_shift"],
            skill_shift={skill: value["skill_shift"][skill] for skill in DIMENSIONS},
        )
    except (KeyError, TypeError):
        raise ReplayGateRefusal("replay_gate_limits_invalid") from None
    numbers = (
        limits["changed_levels"],
        limits["largest_skill_shift"],
        *limits["skill_shift"].values(),
    )
    if not all(type(number) in (int, float) and 0 <= number < math.inf for number in numbers):
        raise ReplayGateRefusal("replay_gate_limits_invalid")
    return limits


def _baseline(folder):
    """(limits, {file name: levels}, {file name: sha256}, sha256 of baseline.json)."""
    raw = _read(folder / "baseline.json")
    try:
        settings = json.loads(raw)
        names, limits = settings["tables"], _limits(settings["limits"])
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError):
        raise ReplayGateRefusal("replay_gate_baseline_invalid") from None
    if type(names) is not list or [type(name) for name in names] != [str] * 3:
        raise ReplayGateRefusal("replay_gate_baseline_needs_three_tables")
    files = {name: _read(folder / name) for name in names}
    hashes = {name: digest(table) for name, table in files.items()}
    tables = {name: _levels(table, name) for name, table in files.items()}
    # Equal levels are one judge pass, also when the files differ in row order or columns.
    # A repeated pass would count twice.
    if any(tables[one] == tables[other] for one, other in combinations(names, 2)):
        raise ReplayGateRefusal("replay_gate_baseline_table_repeated")
    cells = set(tables[names[0]])
    every_skill = {(session, skill) for session, _ in cells for skill in DIMENSIONS}
    if not cells or any(set(table) != every_skill for table in tables.values()):
        raise ReplayGateRefusal("replay_gate_baseline_cells_differ")
    return limits, tables, hashes, digest(raw)


def compare(candidate, baseline):
    """The receipt of one comparison: the verdict, its numbers and limits, and the inputs.

    changed_levels is the share of changed levels over every pair of the candidate and one
    baseline table. A skill shift is the mean level difference over the same pairs. A number
    is outside when it is above its limit; a number equal to its limit is within.
    """
    candidate = Path(candidate)
    limits, tables, hashes, settings_hash = _baseline(Path(baseline))
    raw = _read(candidate)
    levels = _levels(raw, candidate.name)
    if set(levels) != set(next(iter(tables.values()))):
        raise ReplayGateRefusal("replay_gate_candidate_cells_differ")
    # A stored pass can be the candidate. Compared with itself it never differs, so that
    # table is left out.
    left_out = [name for name, table in tables.items() if table == levels]
    used = {name: table for name, table in tables.items() if name not in left_out}

    differences = {skill: [] for skill in DIMENSIONS}
    changed_items = []
    for (session, skill), level in sorted(levels.items()):
        stored = {name: table[session, skill] for name, table in used.items()}
        differences[skill].extend(level - other for other in stored.values())
        if set(stored.values()) != {level}:
            changed_items.append(
                dict(session_id=session, skill=skill, candidate=level, baseline=stored)
            )

    pairs = [difference for skill in DIMENSIONS for difference in differences[skill]]
    changed = sum(difference != 0 for difference in pairs)
    # One division of two integers, so that a number on its decimal limit compares as equal.
    shifts = {skill: sum(values) / len(values) for skill, values in differences.items()}
    largest = max(DIMENSIONS, key=lambda skill: abs(shifts[skill]))
    share = changed / len(pairs)

    exceeded = []
    if share > limits["changed_levels"]:
        exceeded.append("changed_levels")
    if abs(shifts[largest]) > limits["largest_skill_shift"]:
        exceeded.append("largest_skill_shift")
    exceeded += [
        f"skill_shift.{skill}"
        for skill in DIMENSIONS
        if abs(shifts[skill]) > limits["skill_shift"][skill]
    ]
    return dict(
        verdict="outside limits" if exceeded else "within limits",
        limits_exceeded=exceeded,
        sessions=len({session for session, _ in levels}),
        changed_levels=dict(
            changed=changed, compared=len(pairs), share=share, limit=limits["changed_levels"]
        ),
        largest_skill_shift=dict(
            skill=largest, shift=shifts[largest], limit=limits["largest_skill_shift"]
        ),
        skill_shift={
            skill: dict(shift=shifts[skill], limit=limits["skill_shift"][skill])
            for skill in DIMENSIONS
        },
        changed_items=changed_items,
        candidate=dict(file=candidate.name, sha256=digest(raw)),
        baseline=dict(settings_sha256=settings_hash, tables=hashes, left_out=left_out),
    )
