"""Assemble judge prompts solely from the rubric's pinned existing prose.

engine_score, engine_request and version_pins call generate_prompts on the live score path.
The ordered recipe and its conditions carry structure, never new prompt prose.
"""

import json
import re
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path

from aiw_scoring.library_assembly import assemble
from aiw_scoring.rubric import RubricError, _package_root, _pin, read_json
from aiw_scoring.rubric_generation import generation_plan
from aiw_scoring.rubric_schemas import generate_schemas

CANDIDATES = b"{{CANDIDATES}}"
PLACEHOLDERS = (b"{{FACTS_SHEET}}", b"{{PACKET}}", b"{{DIMENSION_INSTRUCTIONS}}")
# L495: the facts sheet line of each dimension prompt (line 7, or a dil_4 block) names the
# calculation fields in a slot. The pinned prose holds the Study 1 fill; the frame sentence
# around the slot never changes.
SLOT_LINE = b"- The facts sheet holds the scenario facts: "
STUDY1_FIELDS = ("headcount", "cost_formula")


def _field_names(fields):
    return [f"the {field.replace('_', ' ')}".encode() for field in fields]


def _lead(fields):
    """The slot that opens the line: "the headcount, the cost formula"."""
    return b", ".join(_field_names(fields))


def _tail(fields):
    """The slot that closes the line: "the headcount and the cost formula"."""
    *rest, last = _field_names(fields)
    return b", ".join(rest) + b" and " + last if rest else last


def _join(items):
    """The list with no calculation fields (L517): "A, B, C" -> "A, B and C", as _tail joins."""
    head, comma, last = items.rpartition(b", ")
    return head + b" and " + last if comma else last


def calculation_fields(spec):
    """The scenario's calculation fields; every facts row names the same ones, maybe none."""
    rows = spec.specification["facts_bindings"]
    found = {tuple(row["to_field"] for row in binding.get("calculations", ())) for binding in rows}
    if len(found) != 1:
        raise RubricError("generation_calculation_fields_mismatch")
    (fields,) = found
    return fields


def fill_calculation_slot(text, fields):
    """Put ``fields`` in the slot of the one facts sheet line; Study 1 bytes stay the same.

    L517: with no fields, the calculation names and their joining words go, and the rest of
    the line stays a list. No word is added; the lead form ends with "with ids" instead.
    """
    lines, found = text.splitlines(keepends=True), 0
    lead, tail = _lead(STUDY1_FIELDS) + b", and, with ids, ", b", " + _tail(STUDY1_FIELDS) + b"."
    for index, line in enumerate(lines):
        if not line.startswith(SLOT_LINE):
            continue
        found += 1
        body = line.removeprefix(SLOT_LINE).rstrip(b"\r\n")
        ending = line[len(SLOT_LINE) + len(body) :]
        if body.startswith(lead) and fields:
            body = _lead(fields) + body[len(_lead(STUDY1_FIELDS)) :]
        elif body.startswith(lead):
            # "<list>, with ids." in place of "with ids, <list>." (same words, reordered).
            body = body[len(lead) :].removesuffix(b".") + b", with ids."
        elif body.endswith(tail):
            rest = body[: -len(tail)]
            body = (rest + b", " + _tail(fields) if fields else _join(rest)) + b"."
        else:
            raise RubricError("generation_calculation_slot_missing")
        lines[index] = SLOT_LINE + body + ending
    if found != 1:
        raise RubricError("generation_calculation_slot_missing")
    return b"".join(lines)


def facts_bytes(spec, facts, *, root=None):
    """Match the approved task overlay before preserving legacy wire formatting."""
    binding = next(
        (
            row
            for row in spec.specification["facts_bindings"]
            if str(row["task"]) == str(facts.get("task"))
        ),
        None,
    )
    if binding is None:
        raise RubricError("generation_facts_binding_missing")
    if binding["overlay_mode"] != "absent_fields_only":
        raise RubricError("generation_facts_overlay_mode")
    root = Path(root).resolve() if root is not None else _package_root()
    overlays = read_json(_pin(root, binding["overlay"], {}))
    approved = read_json(_pin(root, binding["approved"], {}))
    result = deepcopy(facts)
    for name, value in overlays[str(binding["task"])].items():
        result.setdefault(name, value)
        approved.setdefault(name, value)
    if any(result[name] != approved[name] for name in overlays[str(binding["task"])]):
        raise RubricError("packet_facts_mismatch")
    return (json.dumps(result, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


@dataclass(frozen=True)
class GeneratedPackage:
    template: bytes
    instructions: dict
    schemas: dict
    templates: dict[str, bytes] = field(default_factory=dict, kw_only=True)
    wires: dict[str, dict] = field(default_factory=dict, kw_only=True)
    builder: str | None = field(default=None, kw_only=True)

    def render(self, dimension, *, facts_sheet, packet, candidates=None):
        """Fill caller-supplied bytes; this method performs no input-file reads."""
        replacements = dict(
            zip(
                PLACEHOLDERS,
                (facts_sheet, packet, self.instructions[dimension]),
                strict=True,
            )
        )
        if dimension in self.templates:
            if candidates is None:
                raise RubricError("generation_candidates_required")
            replacements[CANDIDATES] = candidates
        elif candidates is not None:
            raise RubricError("generation_candidates_unexpected")
        if any(not isinstance(value, bytes) for value in replacements.values()):
            raise TypeError("generation_render_requires_bytes")
        return re.sub(rb"\{\{.*?\}\}", lambda match: replacements[match[0]],
                      self.templates.get(dimension, self.template))


def generate_prompts(spec, facts):
    plan = generation_plan(spec)
    try:
        template = spec.templates[plan["template"]]
    except KeyError as exc:
        raise RubricError("generation_template_missing") from exc
    if any(template.count(value) != 1 for value in PLACEHOLDERS) or set(
        re.findall(rb"\{\{.*?\}\}", template)
    ) != set(PLACEHOLDERS):
        raise RubricError("generation_template_placeholders")
    contract = spec.specification.get("derivation", {}).get("candidates_contract")
    selected = [row for row in spec.specification["templates"]
                if row["kind"] == "rows" or (row["kind"] == "prompt" and row["dimension"] != "all")]
    templates, builder = {}, None
    if contract:
        builder = contract["builder"]
        for row in selected:
            raw = spec.templates[row["id"]]
            if row["kind"] == "rows":
                continue  # Row schemas are assembled with the canonical answer schemas.
            else:
                placeholders = (*PLACEHOLDERS, CANDIDATES)
                if any(raw.count(value) != 1 for value in placeholders) or set(
                    re.findall(rb"\{\{.*?\}\}", raw)
                ) != set(placeholders):
                    raise RubricError("generation_template_placeholders")
                templates[row["dimension"]] = raw
    from aiw_scoring.library_assembly import schemas

    return GeneratedPackage(template, assemble(spec, facts=facts), generate_schemas(spec, facts),
                            templates=templates, wires=schemas(spec, facts, rows=True),
                            builder=builder)
