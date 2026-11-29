"""Frozen draft 10 prompt schemas, facts additions and facts validation."""

import json
import re
from copy import deepcopy
from pathlib import Path

from aiw_scoring.rubric import RubricError
from aiw_scoring.step_derive import DIMENSIONS

BASELINE = Path(__file__).parent / "schemas" / "steps_v6"
FIELDS = ("material_gaps", "must_not_share", "person_only_steps")
# A must_not_share refusal location that apps/api shows the operator: task 1 or 2, the entry
# index and, when present, a non-empty field. Any other path gives no location.
LOCATION = re.compile(r"task_[12]:must_not_share\[[0-9]+\](?:\..+)?", re.DOTALL)
# The validation revisions the steps_v6 rules know. Callers name one explicitly.
SCORERS = ("draft_9", "draft_10", "draft_11")


def require_scorer(scorer):
    if scorer not in SCORERS:
        raise ValueError("steps_v6_scorer_unknown")
    return scorer


def study1_facts(facts):
    """Overlay only absent fields; explicit caller values remain authoritative."""
    fields = json.loads((BASELINE / "study1-facts-fields.json").read_bytes())
    result = deepcopy(facts)
    for name, value in fields[str(facts["task"])].items():
        result.setdefault(name, value)
    return result


def check_prompts(prompts):
    for dim in DIMENSIONS:
        baseline = json.loads((BASELINE / f"{dim}.schema.json").read_bytes())
        if prompts[dim]["schema"] != baseline:
            raise ValueError("prompt_steps_version_mismatch")


def _located(path):
    path = path.strip()
    return path if LOCATION.fullmatch(path) else None


def validate_facts(facts):
    tm = {item["id"] for group in facts["things_that_matter"] for item in group["items"]}
    if not isinstance(facts["material_gaps"], list) or not set(facts["material_gaps"]) <= tm:
        raise ValueError("invalid_material_gaps")
    if len(facts["material_gaps"]) != len(set(facts["material_gaps"])):
        raise ValueError("duplicate_material_gap")
    for field in ("sources", "person_only_steps", "must_not_share", "open_choices"):
        rows = facts[field]
        if field == "must_not_share" and isinstance(rows, list):
            for index, entry in enumerate(rows):
                location = f"task_{facts.get('task')}:must_not_share[{index}]"
                if not isinstance(entry, dict):
                    raise RubricError(f"invalid_facts_must_not_share:{location}",
                                      location=_located(location))
                for key in entry:
                    if key not in {"id", "text", "markers", "source_ids", "deliverables"}:
                        raise RubricError(f"invalid_must_not_share_key:{location}.{key}",
                                          location=_located(f"{location}.{key}"))
        if not isinstance(rows, list) or any(not isinstance(e.get("id"), str) for e in rows):
            raise ValueError(f"invalid_facts_{field}")
        if len({e["id"] for e in rows}) != len(rows):
            raise ValueError(f"duplicate_facts_{field}")
    for index, entry in enumerate(facts["must_not_share"]):
        location = f"task_{facts.get('task')}:must_not_share[{index}]"
        if not isinstance(entry["markers"], list) or not entry["markers"] or any(
            not isinstance(m, str) or not m.strip() for m in entry["markers"]
        ):
            raise RubricError(f"invalid_must_not_share_markers:{location}.markers",
                              location=_located(f"{location}.markers"))
        for field in ("source_ids", "deliverables"):
            if field not in entry:
                continue
            ids = entry[field]
            if ids == []:
                raise RubricError(f"invalid_must_not_share_{field}:{location}.{field}",
                                  location=_located(f"{location}.{field}"))
            if (not isinstance(ids, list)
                    or any(not isinstance(value, str) or not value for value in ids)
                    or len(ids) != len(set(ids))):
                at = f"{location}.source_ids" if field == "source_ids" else None
                raise RubricError(f"invalid_must_not_share_{field}" + (f":{at}" if at else ""),
                                  location=at and _located(at))
        source_ids = {row["id"] for row in facts["sources"]}
        if "source_ids" in entry and not set(entry["source_ids"]) <= source_ids:
            raise RubricError(f"invalid_must_not_share_source_ids:{location}.source_ids",
                              location=_located(f"{location}.source_ids"))
