"""Static contracts for compiled rubric references and frozen tier metadata."""

from itertools import pairwise

import fastjsonschema

from aiw_scoring.library_triggers import trigger_on
from aiw_scoring.rubric import (
    DIMENSIONS,
    RubricError,
    _check_cycles,
    _ids,
    _require,
    _retired,
    read_json,
)


def _same(actual, expected, label):
    if actual != expected:
        raise RubricError(f"contract_mismatch: {label}")


def check_contract(data, policies, prose, templates, tiers, provenance):
    """Validate inert structure only.

    engine_request builds the judge prompts and engine_score scores.
    """
    retired = set(data["migrations"]["retired_ids"])
    _retired({key: value for key, value in data.items() if key != "migrations"}, retired)
    items = _ids(data["items"], "items")
    gates = _ids(data["gates"], "gates")
    records = _ids(data["records"], "records")
    substeps = {}
    for item in items.values():
        reduction = _require("reduce", item, "item_reducer")
        graded = item["kind"] == "graded"
        if graded != (reduction["kind"] == "graded_steps"):
            raise RubricError("graded_reducer_mismatch")
        if graded:
            steps = _ids(reduction["steps"], "substeps")
            if substeps.keys() & steps.keys():
                raise RubricError("duplicate_id: substeps")
            substeps.update(steps)
            _same(
                reduction["points_possible"],
                len(steps) * reduction["points_per_step"],
                "graded_points",
            )
            hard = _require("hard_gate", item, "graded_hard_gate")
            _require(hard["tier_ref"], steps, "hard_tier")
            if not hard["requires_all_points"]:
                raise RubricError("graded_hard_requires_all_points")
        elif "hard_gate" in item:
            raise RubricError("binary_hard_gate")
    groups = (set(items), set(gates), set(records), set(substeps))
    seen = set()
    for group in groups:
        if seen & group:
            raise RubricError("duplicate_id: inventory_categories")
        seen |= group
    sources = data["sources"]
    _check_cycles(sources)
    for profile in (*policies["source_profiles"].values(), *policies["item_profiles"].values()):
        for name in profile["filters"]:
            _require(name, policies["filters"], "profile_filter")
        if "unknown_policy" in profile:
            _require(profile["unknown_policy"], policies["unknown_policies"], "profile_unknown")
    for source in sources.values():
        if (source["origin"] == "code") != ("code_rule" in source):
            raise RubricError("code_source_rule_required")
        for name in source["filters"]:
            _require(name, policies["filters"], "filter")
        _check_filter_wire(source, source["filters"], policies)
    for row in (*items.values(), *gates.values(), *records.values()):
        source = _require(row["source"], sources, "source")
        if source["dimension"] not in (row["dimension"], "all"):
            raise RubricError("source_dimension_mismatch")
        if source["activation"] != "always" and row.get("activation", "always") == "always":
            raise RubricError("inactive_source_dependency")
        if "prose" in row:
            _require(row["prose"], prose, "prose")
        if "unknown_policy" in row:
            _require(row["unknown_policy"], policies["unknown_policies"], "unknown_policy")
        for name in row.get("filters", ()):
            _require(name, policies["filters"], "filter")
        _check_filter_wire(source, row.get("filters", ()), policies)
    for dim in DIMENSIONS:
        seen = set()
        for row in records.values():
            if row["dimension"] in (dim, "all"):
                if seen & set(row["fields"]):
                    raise RubricError("duplicate_id: record_fields")
                seen.update(row["fields"])
        if seen & (items.keys() | gates.keys() | substeps.keys()):
            raise RubricError("record_scoring_overlap")
    wire_dimensions = [t["dimension"] for t in data["templates"] if t["kind"] == "wire"]
    _same(sorted(wire_dimensions), sorted(DIMENSIONS), "wire_dimensions")
    for template in data["templates"]:
        if template["kind"] != "wire":
            continue
        wire = read_json(templates[template["id"]])
        _local_schema_refs(wire)
        # Pinned wire contracts are existing schema documents, never executable rules.
        try:
            fastjsonschema.compile(wire, use_default=False)
        except fastjsonschema.JsonSchemaException as exc:
            raise RubricError("invalid_wire_schema") from exc
        judge_fields = {
            name
            for name, row in sources.items()
            if row["dimension"] in (template["dimension"], "all")
            and row["origin"] == "judge"
            and trigger_on(row["activation"], {})
        }
        _same(judge_fields, set(wire["required"]), "required_judge_sources")
        if not judge_fields <= wire["properties"].keys():
            raise RubricError("missing_judge_source")
    for template in data["templates"]:
        if template["kind"] != "rows":
            continue
        rows = read_json(templates[template["id"]])
        _local_schema_refs(rows)
        try:
            fastjsonschema.compile(rows, use_default=False)
        except fastjsonschema.JsonSchemaException as exc:
            raise RubricError("candidates_rows_fields") from exc
        wire_template = next((row for row in data["templates"]
                              if row["kind"] == "wire"
                              and row["dimension"] == template["dimension"]), None)
        if wire_template is None:
            raise RubricError("candidates_rows_fields")
        wire = read_json(templates[wire_template["id"]])
        required = ['dis_rows', 'dis_final', 'cannot_assess_items', 'flag', 'certainty']
        if (rows.get('required') != required
                or any(rows['properties'].get(key) != wire['properties'][key]
                       for key in ('flag', 'certainty'))):
            raise RubricError('candidates_rows_fields')
    _retired(policies, retired)
    for raw in (*prose.values(), *templates.values()):
        _retired(raw.decode(), retired)
    task_ids = [row["task"] for row in data["facts_bindings"]]
    if len(task_ids) != len(set(task_ids)):
        raise RubricError("duplicate_id: facts_task")
    _require(data["level_rule"]["floor"]["item"], items, "floor")
    check_level_bands(data["level_rule"])
    _check_tiers(data, items, substeps, tiers, provenance)


def check_level_bands(rule):
    """Levels 1-5 in order from an all-zero first band; L434 strictly rising points,
    L521 count minimums that never fall and can be met (hard <= medium_or_hard <= yes)."""
    bands = rule["bands"]
    if rule["rule"] == "L434":
        if [row["min_points"] for row in bands] != sorted({row["min_points"] for row in bands}):
            raise RubricError("invalid_level_bands")
        _same([row["level"] for row in bands], [1, 2, 3, 4, 5], "level_order")
        _same(bands[0]["min_points"], 0, "first_level_band")
        return
    rows = [(row["min_yes"], row["min_medium_or_hard"], row["min_hard"]) for row in bands]
    if (
        len(set(rows)) != len(rows)
        or any(yes < both or both < hard for yes, both, hard in rows)
        or any(a > b for low, high in pairwise(rows) for a, b in zip(low, high, strict=True))
    ):
        raise RubricError("invalid_level_bands")
    _same([row["level"] for row in bands], [1, 2, 3, 4, 5], "level_order")
    _same(rows[0], (0, 0, 0), "first_level_band")


def _check_filter_wire(source, filters, policies):
    if source["wire"] == "writes" and any(
        policies["filters"][name]["kind"] == "citation_prefix" for name in filters
    ):
        raise RubricError("citation_prefix_writes")


def _check_tiers(data, items, substeps, tiers, provenance):
    calibration = data["calibration"]
    if not isinstance(tiers, dict) or not isinstance(provenance, dict):
        raise RubricError("invalid_tier_artifact")
    declared = {key for key, row in items.items() if row["kind"] == "binary"} | substeps.keys()
    rule = calibration["removal"]
    _require(rule["item"], items, "removal_item")
    effective = declared - ({rule["item"]} if rule["removed"] else set())
    _same(set(calibration["tier_ids"]), effective, "tier_inventory")
    _same(set(tiers), effective, "frozen_tier_inventory")
    _same(set(calibration["initial_tiers"]), declared, "initial_tier_inventory")
    for row in tiers.values():
        if (
            not isinstance(row, dict)
            or set(row) != {"tier", "guess"}
            or row["tier"] not in ("easy", "medium", "hard")
            or type(row["guess"]) is not bool
        ):
            raise RubricError("invalid_final_tier")
    _same(provenance.get("stage"), "B", "final_stage")
    _same(provenance.get("tier_sha256"), calibration["final_tiers"]["sha256"], "tier_provenance")
    _same(provenance.get("stage_a_sha256"), calibration["stage_a_sha256"], "stage_a_provenance")
    _same(
        provenance.get("goal_rule"),
        {k: v for k, v in rule.items() if k != "stage"},
        "goal_provenance",
    )
    stage_a_inherit, stage_a_remap, stage_b = calibration["stages"]
    _same([s["id"] for s in calibration["stages"]], ["A", "A", "B"], "stage_order")
    _same(stage_b["runs"], provenance.get("runs"), "calibration_runs")
    _same(set(stage_a_remap["pending"]), set(stage_b["items"]), "pending_resolution")
    all_stages = [set(stage["items"]) for stage in calibration["stages"]]
    _same(set.union(*all_stages), declared, "calibration_coverage")
    if sum(map(len, all_stages)) != len(declared):
        raise RubricError("duplicate_calibration_item")
    for stage in (stage_a_inherit, stage_a_remap, stage_b):
        for item in (*stage["items"], *stage["pending"]):
            _require(item, dict.fromkeys(declared), "calibration_item")
    for row in items.values():
        expected_policy = (
            "graded"
            if row["kind"] == "graded"
            else "pending_then_majority"
            if row["id"] in stage_b["items"]
            else "remap"
            if row["id"] in stage_a_remap["items"]
            else "conditional_guess"
            if not trigger_on(row["activation"], {})
            else "inherit"
        )
        if row["tier_policy"] != expected_policy:
            raise RubricError("tier_stage_policy_mismatch")
    if calibration["thresholds"]["medium"] >= calibration["thresholds"]["easy"]:
        raise RubricError("invalid_tier_thresholds")
    _ids([dict(id=o["item"]) for o in calibration["overrides"]], "overrides")
    for override in calibration["overrides"]:
        _require(override["item"], dict.fromkeys(declared), "override_item")
    for migration in (*data["migrations"]["merges"], *data["migrations"]["remaps"]):
        _require(migration["to_id"], items, "migration_target")


def _local_schema_refs(value):
    if isinstance(value, dict):
        if "$ref" in value and not value["$ref"].startswith("#/"):
            raise RubricError("external_wire_reference")
        for child in value.values():
            _local_schema_refs(child)
    elif isinstance(value, list):
        for child in value:
            _local_schema_refs(child)
