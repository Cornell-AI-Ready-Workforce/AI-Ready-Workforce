"""A synthetic scenario scoring unit for steps_v1 sessions (L536, L537; test data only).

The unit derives draft 13 with two derive-only items, each a copy of dil_9: WEAK (medium) nested in STRONG
(hard). Its binding and facts sheets are the study1 bytes under the unit's own scenario id and paths.
test_steps_wording.unit_rubric builds the same rubric for steps_feedback alone; this module adds the binding
reference, the wording file and the unit_sha256 that a session snapshot carries.
"""

import hashlib
import json
from functools import lru_cache
from importlib.resources import files

from aiw_scoring.engine_api import compile_unit, unit_sha256

LABEL = "unit_demo_v1"
WEAK, STRONG = "dil_vendor_check", "dil_vendor_all"
# Test-only wording, absent from both live tasks.
WORDING = {WEAK: {"question": "Checks the vendor list twice", "phrase": "checked the vendor list twice",
                  "nested_in": STRONG},
           STRONG: {"question": "Checks every vendor list twice", "phrase": "checked every vendor list twice"}}
RUBRIC, BINDING, TIERS, WORDING_FILE = ("scenario/rubric.json", "scenario/binding.json", "scenario/tiers.json",
                                        "scenario/wording.json")


def _text(path):
    # read_bytes keeps every byte; read_text would translate newlines.
    return files("aiw_scoring").joinpath(path).read_bytes().decode("utf-8")


def _sha(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# The keys require_instrument_snapshot needs: the steps readers take the whole session snapshot envelope
# (instrument_integrity.snapshot_scoring_unit). They read only flow_config and scoring_unit.
ENVELOPE_KEYS = ("snapshot_version", "task_family", "variant", "task_prompt", "pack", "rubric", "attempt",
                 "simulation_spec", "session_scoring_policy")


def envelope(flow_config, **extra):
    """A session instrument snapshot around flow_config, plus extra keys such as scoring_unit."""
    return {**dict.fromkeys(ENVELOPE_KEYS), "flow_config": flow_config, **extra}


def with_sha(unit):
    """The unit as a session snapshot holds it: the unit keys plus their unit_sha256."""
    unit = {key: value for key, value in unit.items() if key != "unit_sha256"}
    return {**unit, "unit_sha256": unit_sha256(unit)}


def demo_unit(*, label=LABEL, wording=True):
    tiers = json.loads(_text("schemas/rubrics/study1-draft13-tiers.json"))
    tiers.update({WEAK: dict(tier="medium", guess=True), STRONG: dict(tier="hard", guess=True)})
    tiers_text = json.dumps(tiers)
    rubric = json.loads(_text("schemas/rubrics/study1-draft13.json"))
    dil_9 = next(row for row in rubric["items"] if row["id"] == "dil_9")
    rubric["items"] += [dict(dil_9, id=WEAK), dict(dil_9, id=STRONG)]
    rubric.update(scenario_id="unit_demo", revision="unit_demo_1",
                  tiers=dict(file=TIERS, block="document", sha256=_sha(tiers_text)))
    binding = json.loads(_text("schemas/rubrics/study1-binding.json"))
    binding.update(scenario_id="unit_demo", rubric_revision="unit_demo_1",
                   tier_source=dict(scenario_id="unit_demo", revision="unit_demo_1", sha256=_sha(tiers_text)))
    sheets = {}
    for row in binding["facts"]:
        sheets[f"scenario/facts-task{row['task']}.json"] = _text(f"rating/facts-sheet-v1-task{row['task']}.json")
        row["approved"]["file"] = f"scenario/facts-task{row['task']}.json"
    unit_files = {RUBRIC: json.dumps(rubric), BINDING: json.dumps(binding), TIERS: tiers_text, **sheets}
    unit = dict(version_label=label, rubric=RUBRIC, binding=BINDING, tiers=TIERS, files=unit_files)
    if wording:
        unit.update(wording=WORDING_FILE, files={**unit_files, WORDING_FILE: json.dumps(WORDING)})
    return with_sha(unit)


def compiled(unit):
    return compile_unit({path: text for path, text in unit["files"].items() if path != unit.get("wording")},
                        unit["rubric"], unit["binding"], unit.get("dimensions"))


@lru_cache(maxsize=128)
def _reference(files, rubric, binding, dimensions):
    resolved = compile_unit(dict(files), rubric, binding, None if dimensions is None else list(dimensions))
    return resolved.binding_id, resolved.binding_sha256, resolved.facts_sha256


def reference(unit):
    """flow_config.scoring_binding of a family whose unit is ``unit``.

    One compile serves every family with the same pin files: most test families share a unit, and a compile costs
    more than the rest of a family's setup. compile_unit reads only these files and the installed package. A unit
    that it refuses is not kept.
    """
    files = tuple(sorted((path, text) for path, text in unit["files"].items() if path != unit.get("wording")))
    dimensions = None if unit.get("dimensions") is None else tuple(unit["dimensions"])
    binding_id, binding_sha256, facts_sha256 = _reference(files, unit["rubric"], unit["binding"], dimensions)
    return {"id": binding_id, "binding_sha256": binding_sha256, "facts_sha256": facts_sha256}
