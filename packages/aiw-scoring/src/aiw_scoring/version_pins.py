"""The 6 version pins of a scoring unit, and the sha256 of one score-version entry.

An imported score version (aiw-score-versions/1) names the package files it was scored
with. unit_pins gives the 6 sha256 pins of a resolved binding (resolve_binding or
unit.compile_unit), with one task for each facts sheet its binding names. version_pins is
unit_pins of the Recovery Day unit as the package ships it (the study1 binding): the
import refuses a bundle whose pins differ, and the bundle builder writes them. Canonical
JSON: keys sorted, separators "," and ":", ASCII, no NaN or infinity.

- rubric_sha256: sha256 of the rubric bytes (CompiledRubric.sha256; study1-draft13.json).
- prompt_sha256: sha256 of the canonical JSON {"task<N>": <sha256>} over the bound tasks.
  Each task value is the sha256 of the canonical JSON {"template": <sha256>, "instructions":
  {<dimension>: <sha256>}, "schemas": {<dimension>: <sha256 of the canonical wire schema>}}
  of generate_prompts on the bound rubric, with the effective facts of that task.
  It covers every prompt byte except the facts sheet and the packet that render fills in.
- levels_table_sha256: sha256 of the canonical JSON of the compiled rubric level_rule: the
  bands, weights and floor that turn counts into levels.
- binding_sha256: sha256 of the binding bytes (ScenarioBinding.sha256).
- tier_source_sha256: the binding tier_source sha256 (the tiers file the rubric pins).
- facts_sha256: sha256 of the canonical JSON {"task<N>": sha256 of the task N facts sheet
  bytes}; flow_config.scoring_binding.facts_sha256.

entry_sha256 is the sha256 of the canonical JSON of one bundle session entry without its
entry_sha256 key.
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import replace
from functools import cache

from aiw_scoring.binding_resolution import ResolvedBinding, resolve_binding, shipped_pins
from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import load_package_rubric
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.rubric_schemas import wire_schema

RECOVERY_DAY = "study1"
# The Recovery Day pin paths; score_versions_pins and engine_local_run read them.
BINDING = "src/aiw_research/schemas/rubrics/study1-binding.json"
RUBRIC = "study1-draft13.json"
SHEETS = {task: f"rating/facts-sheet-v1-task{task}.json" for task in (1, 2)}


def _canonical(value) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode()


def _sha256(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def unit_pins(resolved: ResolvedBinding) -> dict[str, str]:
    """The 6 sha256 pins of a resolved binding (module docstring)."""
    rubric, binding = resolved.rubric, resolved.binding
    tasks = {}
    for task in sorted(row["task"] for row in binding.specification["facts"]):
        facts = check_facts(rubric, task, resolved.facts[task], facts_overlay(binding))
        generated = generate_prompts(rubric, facts)
        prompt = {
            "template": _sha256(generated.template),
            "instructions": {dim: _sha256(raw) for dim, raw in generated.instructions.items()},
            "schemas": {
                dim: _sha256(_canonical(wire_schema(schema)))
                for dim, schema in generated.schemas.items()
            },
        }
        if generated.wires:
            prompt["candidates"] = {
                dim: {"template": _sha256(generated.templates[dim]),
                      "schema": _sha256(_canonical(wire_schema(wire)))}
                for dim, wire in generated.wires.items()
            }
        tasks[f"task{task}"] = _sha256(_canonical(prompt))
    return {
        "rubric_sha256": rubric.sha256,
        "prompt_sha256": _sha256(_canonical(tasks)),
        "levels_table_sha256": _sha256(_canonical(thaw(rubric.specification["level_rule"]))),
        "binding_sha256": binding.sha256,
        "tier_source_sha256": binding.specification["tier_source"]["sha256"],
        "facts_sha256": resolved.facts_sha256,
    }


def version_pins() -> dict[str, str]:
    """The 6 sha256 pins of the installed draft 13 rubric bound to study1 (module docstring)."""
    reference = shipped_pins(RECOVERY_DAY)
    return unit_pins(
        resolve_binding(
            RECOVERY_DAY,
            binding_sha256=reference["binding_sha256"],
            facts_sha256=reference["facts_sha256"],
        )
    )


@cache
def recovery_day_v2_pins() -> dict[str, str]:
    """The L630 engine bound to the unchanged Recovery Day binding and facts."""
    reference = shipped_pins(RECOVERY_DAY)
    resolved = resolve_binding(RECOVERY_DAY, binding_sha256=reference["binding_sha256"],
                               facts_sha256=reference["facts_sha256"])
    rubric = load_package_rubric(
        "study1-draft13-l630.json", outside_pins={}, binding=resolved.binding
    )
    return unit_pins(replace(resolved, rubric=rubric))


def entry_sha256(entry: Mapping) -> str:
    """The entry_sha256 of one score-version session entry."""
    return _sha256(
        _canonical({key: value for key, value in entry.items() if key != "entry_sha256"})
    )
