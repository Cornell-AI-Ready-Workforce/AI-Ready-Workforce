"""Checked package pins and per-dimension prompt receipts for the two export labels.

Pins: the 6 sha256 pins are exactly version_pins() (S3's aiw_scoring.version_pins); this
module computes no pin.

The run config receipts are a different use of the same definitions. facts_sha256 combines
the run config's per-task facts sheet sha256 values with version_pins' facts definition, so
the builder can compare them with the facts_sha256 pin. render_receipts gives the prompt
sha256 values in the engine_rerun receipt form, where a schema sha256 is
sha256(json.dumps(wire_schema(schema))); version_pins hashes the canonical JSON instead, so
these values are never a pin.

Prompt check. The dimensions in the run config's rerun_dimensions were asked with the
prompts that the run config records per task (rubric.template_sha256,
<dimension>_prompt_sha256, <dimension>_schema_sha256: the engine_rerun receipts). The
other dimensions kept the saved answers of the source run, whose revision is the run
config scorer; their prompt is that revision's shipped rubric rendered with the same
effective facts. For each dimension and task, the template, instruction and schema
sha256 of that prompt must equal the deployed draft 13 render. Only sha256 values are
kept; no prompt text.
"""

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.hashes import digest
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import (
    DIMENSIONS,
    SCHEMAS,
    _package_root,
    _read,
    load_package_rubric,
    load_rubric,
    read_json,
)
from aiw_scoring.rubric_schemas import wire_schema
from aiw_scoring.scenario_binding import load_package_binding
from aiw_scoring.score_versions_chunks import ScoreVersionRefusal, canonical_json
from aiw_scoring.version_pins import BINDING, RUBRIC, SHEETS, unit_pins, version_pins

# The lab revision of the deployed rubric (its "revision" field). Lab receipts, run configs
# and saved cells name it as their scorer; a bundle carries chunks.VERSION_LABEL (L536).
RUBRIC_REVISION = "draft_13"
# The shipped rubric of each revision whose saved answers a run can keep.
REVISIONS = {"draft_11": "study1-draft11.json", RUBRIC_REVISION: RUBRIC}
RECEIPTS = ("template_sha256", "{}_prompt_sha256", "{}_schema_sha256")
VERSION_LABELS = {"draft_13": "recovery_day_v1", "draft_15": "recovery_day_v3"}


def facts_sha256(document: Mapping[str, str]) -> str:
    """version_pins' facts_sha256 definition applied to {"task<N>": sheet sha256} receipts."""
    return digest(canonical_json(dict(document)))


def render_receipts(rubric, facts_by_task: Mapping[int, Mapping]) -> dict:
    """{"task<N>": {"template": sha256, "<dimension>": {"instructions": sha256, "schema":
    sha256}}} of the rubric's prompts for each task's effective facts."""
    result = {}
    for task, facts in facts_by_task.items():
        package = generate_prompts(rubric, facts)
        result[f"task{task}"] = dict(
            template=digest(package.template),
            **{
                dim: dict(
                    instructions=digest(package.instructions[dim]),
                    schema=digest(json.dumps(wire_schema(
                        package.wires.get(dim, package.schemas[dim]))).encode()),
                    **({"template": digest(package.templates[dim])}
                       if dim in package.wires else {}),
                )
                for dim in DIMENSIONS
            },
        )
    return result


def _recorded(rubric: Mapping, key: str, task: int):
    values = rubric.get(key)
    return values.get(str(task)) if isinstance(values, dict) else None


@dataclass(frozen=True)
class PackageDraft13:
    """A checked rubric, six pins and render receipts; the default retains the draft 13 API."""

    rubric: Any
    pins: Mapping[str, str]
    renders: Mapping[str, Mapping]
    revision: str = RUBRIC_REVISION

    def check_prompts(self, config: Mapping, tasks: Iterable[int]) -> None:
        """The prompt check (module docstring) for the tasks of the run's sessions."""
        rerun = config.get("rerun_dimensions")
        if (
            not isinstance(rerun, list)
            or not rerun
            or len(set(rerun)) != len(rerun)
            or not set(rerun) <= set(DIMENSIONS)
        ):
            raise ScoreVersionRefusal("score_versions_run_dimensions_invalid")
        kept = self.renders.get(config.get("kept_revision", config.get("scorer")))
        if kept is None and len(rerun) < len(DIMENSIONS):
            raise ScoreVersionRefusal("score_versions_run_scorer_unknown")
        deployed = self.renders[self.revision]
        for dim in DIMENSIONS:
            for task in sorted(set(tasks)):
                if f"task{task}" not in deployed:
                    raise ScoreVersionRefusal("score_versions_task_invalid")
                want = deployed[f"task{task}"]
                if dim in rerun:
                    keys = [key.format(dim) for key in RECEIPTS]
                    got = tuple(_recorded(config["rubric"], key, task) for key in keys)
                else:
                    assert kept is not None
                    have = kept[f"task{task}"]
                    got = (have["template"], have[dim]["instructions"], have[dim]["schema"])
                if got != (want[dim].get("template", want["template"]),
                           want[dim]["instructions"], want[dim]["schema"]):
                    raise ScoreVersionRefusal(f"score_versions_prompt_mismatch_{dim}")


def package_draft13() -> PackageDraft13:
    """The shipped draft 13 package: rubric bound to the study1 binding, pins, renders."""
    root = _package_root()
    sheets = {task: _read(root, path) for task, path in SHEETS.items()}
    binding = load_package_binding(
        BINDING, outside_pins={SHEETS[t]: raw for t, raw in sheets.items()}
    )
    rubric = load_package_rubric(REVISIONS[RUBRIC_REVISION], outside_pins={}, binding=binding)
    overlay = facts_overlay(binding)
    facts = {
        task: check_facts(rubric, task, read_json(raw), overlay) for task, raw in sheets.items()
    }
    # Draft 11 does not bind to the study1 binding; it renders with the same effective facts.
    renders = {
        revision: render_receipts(
            rubric if revision == RUBRIC_REVISION else load_rubric(SCHEMAS / name), facts
        )
        for revision, name in REVISIONS.items()
    }
    return PackageDraft13(rubric, version_pins(), renders)


def package_draft15() -> PackageDraft13:
    """The new engine bound to the exact Recovery Day v3 Study 1 binding and facts."""
    from importlib.resources import files

    from aiw_scoring.unit import compile_unit

    package = files("aiw_scoring")
    rubric, binding = "scenario/study1-draft15.json", "scenario/study1-binding-d15.json"
    paths = {rubric: "schemas/rubrics/study1-draft15.json",
             binding: "schemas/rubrics/study1-binding-d15.json", **{p: p for p in SHEETS.values()}}
    documents = {p: package.joinpath(q).read_bytes().decode() for p, q in paths.items()}
    resolved = compile_unit(documents, rubric, binding)
    facts = {task: check_facts(resolved.rubric, task, value, facts_overlay(resolved.binding))
             for task, value in resolved.facts.items()}
    older = package_draft13()
    return PackageDraft13(resolved.rubric, unit_pins(resolved),
                          {**older.renders, "draft_15": render_receipts(resolved.rubric, facts)},
                          "draft_15")
