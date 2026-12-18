"""Score-version import bundles, format "aiw-score-versions/1" (L526, L527).

A bundle carries the draft 13 levels of sessions that production already scored. The
operator import endpoint stores each session as a version row (score_runs.mode
"lab_import"), so production makes no judge call. One bundle (one JSON chunk) holds:
format "aiw-score-versions/1", version_label "recovery_day_v1", source "lab_import",
lab_run_id, pins (the StepsPins fields: 6 sha256 values, engine_sha, model_route,
reasoning_effort), family_ids and sessions. Each session entry holds session_id, task,
order_rule ("cohort_rotation" or "hash"), dimension_order (the 4 dimensions in packet
header order), packet_sha256, entry_sha256 and dimensions: {dimension: {level,
lower_bound, yes, medium_or_hard, hard, item_statuses, faults, cannot_assess}}. A
cannot_assess row keeps item and reason only; ref and note are free text. A bundle holds
no answer, card, packet or participant text, and no confidence or certainty.

entry_sha256 is version_pins.entry_sha256 (S3 owns it; the import endpoint recomputes
it). canonical_json here is the chunk file encoding only: json.dumps(value,
sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False) as ASCII.

Errors are ScoreVersionRefusal with a fixed code and no input value. One failed check
refuses the whole build, before any chunk is written.
"""

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any
from uuid import UUID

from aiw_scoring.rubric import DIMENSIONS
from aiw_scoring.version_pins import entry_sha256

FORMAT = "aiw-score-versions/1"
VERSION_LABEL = "recovery_day_v1"
SOURCE = "lab_import"
ORDER_RULES = ("cohort_rotation", "hash")
# The body limit of the operator bundle routes (scenario_library_bundles.MAX_BUNDLE_BYTES).
MAX_CHUNK_BYTES = 2 * 1024 * 1024
COUNTS = ("yes", "medium_or_hard", "hard")
ITEM_STATUSES = frozenset({"yes", "no", "not_applicable", "cannot_assess", "not_assessed"})
FAULT_CODES = frozenset({"cannot_assess", "not_assessed"})
CANNOT_ASSESS_REASONS = frozenset({"absent_record", "ai_turn_failed"})
PIN_SHAS = (
    "rubric_sha256",
    "prompt_sha256",
    "levels_table_sha256",
    "binding_sha256",
    "tier_source_sha256",
    "facts_sha256",
)
PIN_FIELDS = (*PIN_SHAS, "engine_sha", "model_route", "reasoning_effort")
SHA256 = re.compile(r"[0-9a-f]{64}")
# score_runs.scorer_version and score_results.scorer_version hold 32 characters.
ENGINE_SHA = re.compile(r"[0-9a-f]{7,32}")
# task_families.id is String(36).
FAMILY_ID = re.compile(r"[A-Za-z0-9_-]{1,36}")
LAB_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,99}")


class ScoreVersionRefusal(ValueError):
    """A fixed code; never an input value."""


def is_session_id(value):
    """True for a session id in the source run format: a lowercase hyphenated UUID."""
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def canonical_json(value) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def item_names(rubric) -> dict[str, frozenset[str]]:
    """Per dimension, every item, graded step and gate id of the rubric. A cell key outside
    these is refused: it would be a hashed free-text name."""
    spec = rubric.specification
    names: dict[str, set[str]] = {dim: set() for dim in DIMENSIONS}
    for row in spec["items"]:
        names[row["dimension"]].add(row["id"])
        names[row["dimension"]].update(step["id"] for step in row["reduce"].get("steps", ()))
    for row in spec["gates"]:
        names[row["dimension"]].add(row["id"])
    return {dim: frozenset(values) for dim, values in names.items()}


def step_tiers(rubric) -> dict[str, tuple[str, str]]:
    """Every binary item and graded step of the rubric, in rubric order, as (dimension, tier).
    Gates have no tier and are left out."""
    rows = {}
    for row in rubric.specification["items"]:
        for step in [step["id"] for step in row["reduce"].get("steps", ())] or [row["id"]]:
            rows[step] = (row["dimension"], rubric.tiers[step]["tier"])
    return rows


def _code(value) -> bool:
    return isinstance(value, str) and value in FAULT_CODES


def dimension_record(cell: Mapping, names: frozenset[str]) -> dict:
    """The record fields of one draft 13 cell, after the record checks."""
    level = cell.get("level")
    if type(level) is not int or not 1 <= level <= 5:
        raise ScoreVersionRefusal("score_versions_level_invalid")
    if type(cell.get("lower_bound")) is not bool:
        raise ScoreVersionRefusal("score_versions_lower_bound_invalid")
    counts: list[Any] = [cell.get(name) for name in COUNTS]
    yes, medium_or_hard, hard = counts
    if any(type(value) is not int or value < 0 for value in counts) or not (
        hard <= medium_or_hard <= yes
    ):
        raise ScoreVersionRefusal("score_versions_counts_invalid")
    statuses = cell.get("item_statuses")
    if not isinstance(statuses, dict) or any(
        key not in names or not isinstance(value, str) or value not in ITEM_STATUSES
        for key, value in statuses.items()
    ):
        raise ScoreVersionRefusal("score_versions_item_statuses_invalid")
    faults = cell.get("faults")
    if not isinstance(faults, dict) or any(
        key not in names or not (type(value) is bool or _code(value))
        for key, value in faults.items()
    ):
        raise ScoreVersionRefusal("score_versions_faults_invalid")
    rows = cell.get("cannot_assess")
    if not isinstance(rows, list) or any(
        not isinstance(row, dict)
        or row.get("item") not in names
        or not isinstance(row.get("reason"), str)
        or row["reason"] not in CANNOT_ASSESS_REASONS
        for row in rows
    ):
        raise ScoreVersionRefusal("score_versions_cannot_assess_invalid")
    return dict(
        level=level,
        lower_bound=cell["lower_bound"],
        yes=yes,
        medium_or_hard=medium_or_hard,
        hard=hard,
        item_statuses=dict(statuses),
        faults=dict(faults),
        # ref and note are free text; the record keeps the item and the fixed reason code.
        cannot_assess=[dict(item=row["item"], reason=row["reason"]) for row in rows],
    )


def session_entry(
    session_id: str,
    task: int,
    *,
    order_rule: str,
    dimension_order: Sequence[str],
    packet_sha256: str,
    cells: Mapping[str, Mapping],
    names: Mapping[str, frozenset[str]],
    dimensions: Iterable[str] = DIMENSIONS,
) -> dict:
    """One bundle session entry with its entry_sha256; ``cells`` maps each dimension to its cell.

    ``dimensions`` names the scored dimensions: the 4 by default, or a scoring unit's subset (L760).
    ``dimension_order`` and ``cells`` name exactly those dimensions."""
    if not is_session_id(session_id):
        raise ScoreVersionRefusal("score_versions_session_id_invalid")
    if type(task) is not int or task not in (1, 2):
        raise ScoreVersionRefusal("score_versions_task_invalid")
    if order_rule not in ORDER_RULES:
        raise ScoreVersionRefusal("score_versions_order_rule_invalid")
    order, scored = list(dimension_order), list(dimensions)
    if not scored or len(scored) != len(set(scored)) or not set(scored) <= set(DIMENSIONS):
        raise ScoreVersionRefusal("score_versions_dimensions_invalid")
    if len(order) != len(scored) or set(order) != set(scored):
        raise ScoreVersionRefusal("score_versions_dimension_order_invalid")
    if not isinstance(packet_sha256, str) or not SHA256.fullmatch(packet_sha256):
        raise ScoreVersionRefusal("score_versions_packet_sha256_invalid")
    if set(cells) != set(scored):
        raise ScoreVersionRefusal("score_versions_dimensions_invalid")
    entry = dict(
        session_id=session_id,
        task=task,
        order_rule=order_rule,
        dimension_order=order,
        packet_sha256=packet_sha256,
        dimensions={
            dim: dimension_record(cells[dim], names[dim]) for dim in DIMENSIONS if dim in cells
        },
    )
    entry["entry_sha256"] = entry_sha256(entry)
    return entry


def check_pins(pins: Mapping, expected: Mapping[str, str]) -> dict:
    """The bundle pins: every sha256 pin equals the package draft 13 value in ``expected``."""
    if set(pins) != set(PIN_FIELDS):
        raise ScoreVersionRefusal("score_versions_pins_invalid")
    for name in PIN_SHAS:
        if pins[name] != expected[name]:
            raise ScoreVersionRefusal(f"score_versions_{name}_mismatch")
    if not isinstance(pins["engine_sha"], str) or not ENGINE_SHA.fullmatch(pins["engine_sha"]):
        raise ScoreVersionRefusal("score_versions_engine_sha_invalid")
    for name in ("model_route", "reasoning_effort"):
        if not isinstance(pins[name], str) or not pins[name]:
            raise ScoreVersionRefusal(f"score_versions_{name}_invalid")
    return {name: pins[name] for name in PIN_FIELDS}


def chunk_bytes(bundle: Mapping) -> int:
    """The larger of the written bytes and the json.dumps default form, which spends a space
    after each separator, so a client that re-encodes the body stays under the limit."""
    return max(len(canonical_json(bundle)) + 1, len(json.dumps(bundle, allow_nan=False).encode()))


def bundles(
    *,
    lab_run_id: str,
    pins: Mapping,
    expected_pins: Mapping[str, str],
    family_ids: Iterable[str],
    entries: Sequence[Mapping],
    max_bytes: int = MAX_CHUNK_BYTES,
    version_label: str = VERSION_LABEL,
    dry_run: bool = False,
) -> list[dict]:
    """Split the entries, in order, into complete bundles of at most ``max_bytes`` each."""
    if not isinstance(lab_run_id, str) or not LAB_RUN_ID.fullmatch(lab_run_id):
        raise ScoreVersionRefusal("score_versions_lab_run_id_invalid")
    families = list(family_ids)
    if (
        not families
        or len(set(families)) != len(families)
        or not all(isinstance(value, str) and FAMILY_ID.fullmatch(value) for value in families)
    ):
        raise ScoreVersionRefusal("score_versions_family_ids_invalid")
    if not entries:
        raise ScoreVersionRefusal("score_versions_no_sessions")
    sessions = [entry["session_id"] for entry in entries]
    if len(set(sessions)) != len(sessions):
        raise ScoreVersionRefusal("score_versions_session_repeated")
    if any(entry["entry_sha256"] != entry_sha256(entry) for entry in entries):
        raise ScoreVersionRefusal("score_versions_entry_sha256_mismatch")
    if version_label not in (VERSION_LABEL, "recovery_day_v3"):
        raise ScoreVersionRefusal("score_versions_version_label_invalid")
    header = dict(
        format="aiw-score-versions-dry-run/1" if dry_run else FORMAT,
        version_label=version_label,
        source=SOURCE,
        lab_run_id=lab_run_id,
        pins=check_pins(pins, expected_pins),
        family_ids=families,
    )
    # Both encodings of a list add one separator per further item: "," or ", ".
    empty = dict(header, sessions=[])
    base = (len(canonical_json(empty)) + 1, len(json.dumps(empty).encode()))
    result: list[dict] = []
    sizes: tuple[int, ...] | None = None
    for entry in entries:
        size = (len(canonical_json(entry)) + 1, len(json.dumps(entry, allow_nan=False)) + 2)
        if sizes is not None and max(a + b for a, b in zip(sizes, size, strict=True)) <= max_bytes:
            result[-1]["sessions"].append(entry)
            sizes = tuple(a + b for a, b in zip(sizes, size, strict=True))
            continue
        sizes = (base[0] + size[0] - 1, base[1] + size[1] - 2)
        if max(sizes) > max_bytes:
            raise ScoreVersionRefusal("score_versions_entry_too_large")
        result.append(dict(header, sessions=[entry]))
    return result
