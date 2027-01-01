"""Content-keyed library metadata and per-compiled-unit scoring state."""

import hashlib
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

import fastjsonschema

from aiw_scoring.rubric import RubricError

CANDIDATE_DRAFTS = {"s3": 15, "s4": 16}
LIBRARY_SNAPSHOT_PATH = "src/aiw_research/schemas/library/snapshots/{name}.json"


def choice_of(spec):
    data = spec.specification
    return data.get("library", data.get("derivation", {}).get("library"))


def _definitions(root, name, digest):
    from aiw_scoring.library import load_entries, load_snapshot

    try:
        snapshot = load_snapshot(name, root=Path(root))
    except KeyError as exc:
        raise RubricError("unit_library_snapshot_unknown") from exc
    if digest is not None:
        raw = (Path(root) / "snapshots" / f"{name}.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise RubricError("unit_library_snapshot_unknown")
    return snapshot, load_entries(root=Path(root), snapshot=snapshot)


def definitions(choice=None, dimensions=None):
    """The snapshot and entries of a library choice, with its pins checked.

    This is the one place that applies the six-item Discernment rule. select_library passes the
    unit's declared ``dimensions`` (L760): the choice may hold only their items and gates, and
    it must hold the six exactly when Discernment is declared, so a four-dimension unit is
    refused exactly as before. A load without dimensions (the runtime of a compiled unit)
    refuses only part of the six.
    """
    from aiw_scoring.library import library_root

    if choice is None:
        return _definitions(str(library_root()), "s1", None)
    pin = choice["snapshot"]
    path = PurePosixPath(pin["file"])
    name = path.stem
    if (str(path) != LIBRARY_SNAPSHOT_PATH.format(name=name)
            or pin["block"] != "document"):
        raise RubricError("unit_library_snapshot_unknown")
    snapshot, entries = _definitions(str(library_root()), name, pin["sha256"])
    from aiw_scoring.library_bodies import check_declared_items, check_fixed_choice

    if dimensions is not None:
        check_declared_items(snapshot, entries, choice, dimensions)
    declares_discernment = dimensions is not None and "discernment" in dimensions
    check_fixed_choice(snapshot, choice, required=declares_discernment)
    for item, digest in choice["items"].items():
        if snapshot["items"].get(item) != digest:
            raise RubricError(f"unit_item_hash_mismatch:{item}")
    return snapshot, entries


@dataclass
class UnitRuntime:
    key: str
    snapshot: Any
    entries: Any
    sources: frozenset
    source_triggers: dict
    item_triggers: dict
    conditions: tuple
    base: Any = None
    overlays: dict = field(default_factory=dict)


def runtime(spec):
    cached = getattr(spec, "_library_runtime", None)
    if cached is not None:
        return cached
    from aiw_scoring.rubric_generation import generation_plan

    choice = choice_of(spec)
    snapshot, entries = definitions(choice) if choice is not None else (None, {})
    sources = set(spec.specification["sources"])
    source_triggers: dict[str, set[str]] = {}
    item_triggers: dict[str, str] = {}
    if choice is not None:
        sources = set(snapshot["frame_sources"])
        for item in choice["items"]:
            entry = entries[item]
            condition = (f"nonempty:{entry['trigger']['facts_field']}" if entry["trigger"]
                         else "always")
            if entry["trigger"]:
                item_triggers[item] = condition
            for source in entry["judge_sources"]:
                sources.add(source)
                source_triggers.setdefault(source, set()).add(condition)
        from aiw_scoring.library_judged import source_names

        sources.update(source_names(spec))
        sources.update(name for name, row in spec.specification["sources"].items()
                       if row["dimension"] in snapshot.get("fixed_dimensions", ())
                       and row["origin"] == "judge")
    conditions = {row.get("activation", "always") for section in ("sources", "items", "records")
                  for row in (spec.specification[section].values() if section == "sources"
                              else spec.specification[section])}
    conditions.update(value for values in source_triggers.values() for value in values)
    conditions.update(item_triggers.values())
    plan = generation_plan(spec)
    conditions.update(section["when"] for dim in plan["dimensions"] for section in dim["sections"])
    conditions.update(section["when"] for section in plan["schema_sections"])
    raw = json.dumps([spec.specification, spec.policies, spec.tiers, spec.receipts, spec.sha256],
                     default=dict, sort_keys=True, separators=(",", ":")).encode()
    cached = UnitRuntime(
        hashlib.sha256(raw).hexdigest(), snapshot, entries, frozenset(sources),
        {source: tuple(sorted(values)) for source, values in source_triggers.items()},
        item_triggers, tuple(sorted(conditions)),
    )
    # A private, derived cache leaves the frozen rubric data and equality contract unchanged.
    object.__setattr__(spec, "_library_runtime", cached)
    return cached


@lru_cache(maxsize=128)
def _compiled_schema(raw):
    return fastjsonschema.compile(json.loads(raw), use_default=False)


def compiled_validator(schema):
    return _compiled_schema(json.dumps(schema, separators=(",", ":")))
