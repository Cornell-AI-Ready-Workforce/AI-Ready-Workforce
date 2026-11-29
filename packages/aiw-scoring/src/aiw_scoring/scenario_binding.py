"""Per-scenario facts binding for the generic draft 13 rubric (owner locks L492-L495, O4).

A binding names its scenario, its approved facts sheet per task (tasks 1 and 2, or task 1
alone for a Task-1-only scenario, L500), its facts overlay, its material_gaps suffix map,
its dil_9 source exclusions, its calculation fields (optional), its tier source and the
rubric revision it allows. load_binding reads every pin and
checks the effective facts of each task; load_rubric(..., binding=...) then uses the
binding facts rows in place of the base rubric rows and checks the binding against the
derivation rubric (rubric_derivation.bind_derivation). Errors are fixed codes or pin
paths; none repeats a binding key, a field name or a facts value.
"""

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from aiw_scoring.rubric import (
    PackageRoot,
    RubricError,
    _freeze,
    _package_root,
    _pin,
    _read,
    _validate,
    read_json,
)
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.step_prompts_v6 import validate_facts

# The other packet header row keys (packets._Packet.render) and the table head "Field",
# in lower case. A primary_source_label equal to one, in any case, would overwrite that
# row or be skipped by rating_packet.parse_packet (L518).
RESERVED_SOURCE_LABELS = frozenset(
    {"field", "session", "session record", "task", "task brief", "dimension order", "facts sheet"}
)


@dataclass(frozen=True)
class ScenarioBinding:
    """A checked binding. ``overlay`` is the overlay document, keyed by task."""

    specification: Any
    overlay: Any
    receipts: Any
    sha256: str

    def facts_rows(self):
        """The base rubric facts_bindings rows this binding stands for, in their key order."""
        data = self.specification
        rows = []
        for row in data["facts"]:
            result = dict(
                task=row["task"],
                approved=thaw(row["approved"]),
                overlay=thaw(data["overlay"]),
                overlay_mode="absent_fields_only",
                effective_sha256=row["effective_sha256"],
            )
            if "calculations" in data:
                result["calculations"] = thaw(data["calculations"])
            rows.append(result)
        return rows


def _parse(raw, code):
    """read_json with a fixed code: its own messages name duplicate keys."""
    try:
        return read_json(raw)
    except RubricError:
        raise RubricError(code) from None


def _compile(raw, root):
    if len(raw) > 20_000:
        raise RubricError("binding_file_too_large")
    data = _parse(raw, "binding_json_invalid")
    try:
        _validate(data, "binding.schema.json")
    except RubricError:
        # A schema message names extra keys and the values that fail a rule.
        raise RubricError("binding_schema_invalid") from None
    if data.get("primary_source_label", "").lower() in RESERVED_SOURCE_LABELS:
        raise RubricError("binding_primary_source_label_reserved")
    # L500: a Task-1-only scenario binds task 1 alone.
    if sorted(row["task"] for row in data["facts"]) not in ([1], [1, 2]):
        raise RubricError("binding_facts_tasks")
    pins = {}
    overlay = _parse(_pin(root, data["overlay"], pins), "binding_pin_json_invalid")
    sources = set()
    for row in data["facts"]:
        facts = _parse(_pin(root, row["approved"], pins), "binding_pin_json_invalid")
        if facts.get("task") != row["task"]:
            raise RubricError("facts_task_mismatch")
        fields = overlay.get(str(row["task"])) if isinstance(overlay, dict) else None
        if not isinstance(fields, dict):
            raise RubricError("binding_overlay_task_missing")
        for key, value in fields.items():
            facts.setdefault(key, value)
        effective = hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
        if effective != row["effective_sha256"]:
            raise RubricError("effective_facts_hash_mismatch")
        # Today's base rubric check, now only when the binding has a calculations block.
        # check_consumers repeats the to_field rule with the field name in its message,
        # so the binding refuses first with a fixed code.
        for mapping in data.get("calculations", ()):
            if mapping["from_field"] not in facts:
                raise RubricError("binding_calculation_field_missing")
            if mapping["to_field"] not in mapping["from_field"]:
                raise RubricError("binding_calculation_field_invalid")
        rows = facts.get("sources")
        if not isinstance(rows, list) or any(not isinstance(item, dict) for item in rows):
            raise RubricError("binding_facts_sources_invalid")
        try:
            validate_facts(facts)
        except KeyError as exc:
            raise RubricError(f"facts_field_missing: {exc.args[0]}") from None
        except RubricError:
            raise
        except ValueError as exc:
            raise RubricError(str(exc)) from None
        sources.update(item.get("id") for item in rows)
    if not set(data["source_exclusions"]) <= sources:
        raise RubricError("binding_source_exclusion_unknown")
    return ScenarioBinding(
        specification=_freeze(data),
        overlay=_freeze(overlay),
        # Pin receipts: load_rubric adds them in place of the base rubric facts pins.
        receipts=_freeze(pins),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def load_binding(path, *, root=None):
    """Load a binding from a repository checkout (gates and tests)."""
    root = Path(root).resolve() if root is not None else _package_root()
    return _compile(Path(path).read_bytes(), root)


def load_package_binding(path, *, outside_pins):
    """Load a binding of the installed package or one the caller passes as bytes.

    ``path`` follows the pin rule: a path under src/aiw_research/ is a package resource,
    such as src/aiw_research/schemas/rubrics/study1-binding.json; any other path and every
    other pin it names (today the approved facts sheets) come from ``outside_pins``,
    a mapping of path to bytes. A missing or unused key is refused.
    """
    root = PackageRoot(MappingProxyType(dict(outside_pins)), set())
    binding = _compile(_read(root, path), root)
    extra = root.outside.keys() - root.used
    if extra:
        paths = ", ".join(sorted(map(str, extra)))
        raise RubricError(f"outside_pin_extra: {paths}", location=paths.strip())
    return binding
