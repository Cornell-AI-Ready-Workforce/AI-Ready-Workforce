"""Closed derive-only overlays: keep the pinned judge contract and frozen tiers.

The base owns admission and evidence correction. An overlay can add binary
items, retire output gates, classify a fault, and expose a code-only flag.
It can also replace the level rule, make a fault information only and add a
code-detected fault (L521). Its description_contract section replaces the
Description prompt and wire schema and adds judge-read faults that block
level 5 (L523). Draft 16 also pins Delegation and selects Description timing
from the unit dimensions.
"""

import hashlib
from copy import deepcopy
from dataclasses import replace
from functools import cache

import fastjsonschema

from aiw_scoring.engine_cell import TEXT_KEYS, reserved_cell_fields
from aiw_scoring.library_judged import compile_item, scoring_base
from aiw_scoring.rubric import (
    DIMENSIONS,
    RubricError,
    _freeze,
    _meta_schema,
    _pin,
    _safe_path,
    _validate,
    load_base,
    read_json,
)
from aiw_scoring.rubric_candidates import is_draft16
from aiw_scoring.rubric_checks import check_level_bands


@cache
def _level_rule_validator():
    definitions = read_json(_meta_schema("rubric.schema.json"))["definitions"]
    schema = {"$ref": "#/definitions/levels", "definitions": definitions}
    return fastjsonschema.compile(schema, use_default=False)


def _validate_level_rule(rule):
    """A derivation level rule must be a rubric.schema.json level rule (L434 or L521)."""
    try:
        _level_rule_validator()(rule)
    except fastjsonschema.JsonSchemaException as exc:
        raise RubricError(f"schema: {exc.message}") from exc
    check_level_bands(rule)


def thaw(value):
    if hasattr(value, "items"):
        return {key: thaw(child) for key, child in value.items()}
    if isinstance(value, tuple):
        return [thaw(child) for child in value]
    return value


def bind_derivation(data, binding):
    """The derivation rows of one scenario (O4). The binding names the allowed revision
    and tier source, maps its material_gaps suffixes onto the rubric gap kinds and
    supplies source exclusions. Draft 16 retains the rubric exclusions and admits
    request_email. Older engines replace the rubric list with the binding list."""
    spec = binding.specification
    if spec["rubric_revision"] != data["revision"]:
        raise RubricError("binding_revision_mismatch")
    source = spec["tier_source"]
    # L492: every scenario uses the tiers this rubric pins (Study 1 draft 13 at launch).
    if (source["scenario_id"], source["revision"], source["sha256"]) != (
        data["scenario_id"],
        data["revision"],
        data["tiers"]["sha256"],
    ):
        raise RubricError("binding_tier_source_mismatch")
    kinds = {kind for rule in data["gap_flags"] for kind in rule["suffixes"].values()}
    if set(spec["gap_kinds"].values()) != kinds:
        raise RubricError("binding_gap_kinds_mismatch")
    result = deepcopy(data)
    for rule in result["gap_flags"]:
        own = set(rule["suffixes"].values())
        rule["suffixes"] = {key: kind for key, kind in spec["gap_kinds"].items() if kind in own}
    for row in result["items"]:
        if "judge" in row:
            continue
        if row["reduce"] == "named_basis":
            exclusions = list(spec["source_exclusions"])
            if row["id"] == "dil_9" and is_draft16(data):
                # A copied scenario binding may still carry the old email exclusion.
                row["exclude"].extend(key for key in exclusions if key != "request_email")
            else:
                row["exclude"] = exclusions
    return result


def _without_description(plan):
    result = deepcopy(plan)
    for row in result["dimensions"]:
        if row["dimension"] == "description":
            row["sections"] = None
    return result


def merge_description_contract(data, contract, root, receipts):
    """Merge the overlay Description contract into the expanded base before it compiles.

    The contract pins replace the Description wire template and the generation plan,
    whose other dimensions must stay the same. Its prose names are new. Each fault reads
    a new act-id source and blocks level 5 the way des_15 does (L523). The derive,
    coverage and changes files are pinned for receipts only. The base checks then run
    on the merged rubric.
    """
    for name in ("derive", "coverage", "changes"):
        _pin(root, contract[name], receipts)
    wire = [r for r in data["templates"] if (r["kind"], r["dimension"]) == ("wire", "description")]
    generation = [r for r in data["templates"] if r["kind"] == "generation"]
    if len(wire) != 1 or len(generation) != 1:
        raise RubricError("description_contract_template")
    plan = read_json(_pin(root, contract["generation"], {}))
    _validate(plan, "generation.schema.json")
    if _without_description(plan) != _without_description(
        read_json(_pin(root, generation[0]["pin"], {}))
    ):
        raise RubricError("description_contract_generation")
    wire[0]["pin"] = dict(contract["wire"])
    generation[0]["pin"] = dict(contract["generation"])
    if data["prose"].keys() & contract["prose"].keys():
        raise RubricError("description_contract_prose")
    data["prose"].update(deepcopy(contract["prose"]))
    # A fault id is a cell key: the code_faults rules, plus the text keys a cell hashes.
    reserved = reserved_cell_fields(data) | TEXT_KEYS
    taken = {row["id"] for section in ("items", "gates", "records") for row in data[section]}
    taken |= {
        step["id"]
        for item in data["items"]
        if item["kind"] == "graded"
        for step in item["reduce"]["steps"]
    }
    taken |= set(data["migrations"]["retired_ids"])
    for row in contract["faults"]:
        if row["id"] in reserved or row["id"] in taken or row["id"] in data["sources"]:
            raise RubricError("description_contract_fault")
        if row["source"] in data["sources"]:
            raise RubricError("description_contract_fault")
        if row["prose"] not in contract["prose"]:
            raise RubricError("description_contract_fault")
        taken.add(row["id"])
        data["sources"][row["source"]] = {"dimension": "description", "profile": row["profile"]}
        data["gates"].append(
            {
                "id": row["id"],
                "dimension": "description",
                "source": row["source"],
                "predicate": "nonempty",
                "applicability": "always",
                # The des_15 policy: an unread list is an unknown fault (fault_unknown).
                "unknown_policy": "fault",
                "effect": dict(row["effect"]),
                "prose": row["prose"],
            }
        )


def compile_derivation(data, raw, root, binding=None, *, description_contract=True,
                       dimensions=DIMENSIONS):
    if "protected_match" in data and data["protected_match"] not in (
        "exact_string", "normalized_string"
    ):
        raise RubricError("evidence_protected_match")
    options = {key: data[key] for key in ("protected_match", "exclude_items") if key in data}
    if options:
        _validate(options, "unit-options.schema.json")
    schema_name = ("derivation-candidates.schema.json" if data.get("candidates_contract")
                   else "derivation.schema.json")
    _validate({key: value for key, value in data.items() if key not in options}, schema_name)
    receipts = {
        schema_name: hashlib.sha256(_meta_schema(schema_name)).hexdigest()
    }
    if options:
        receipts["unit-options.schema.json"] = hashlib.sha256(
            _meta_schema("unit-options.schema.json")
        ).hexdigest()
    base_raw = _pin(root, data["base"], receipts)
    if read_json(base_raw).get("schema_version") != "1":
        raise RubricError("derivation_base_version")
    if not description_contract:
        if "description_contract" not in data:
            raise RubricError("description_contract_missing")
        # L523: saved answers from a prompt that predates the contract; the spec says so.
        data = {key: value for key, value in data.items() if key != "description_contract"}
    contract = data.get("description_contract")
    if contract and {row["id"] for row in contract["faults"]} & set(data["remove_gates"]):
        raise RubricError("description_contract_fault")
    base = load_base(_safe_path(root, data["base"]["file"]), root, binding, contract,
                     candidates=data.get("candidates_contract"))
    if is_draft16(data):
        # Only the judge can distinguish reply style from an instruction to ask first.
        base_data = thaw(base.specification)
        ask = next(row for row in base_data["items"] if row["id"] == "des_13")
        ask["filters"].remove("before_file")
        base = replace(base, specification=_freeze(base_data))
    if ("description_no_discernment" in base.prose and "description" in dimensions
            and "discernment" not in dimensions):
        from aiw_scoring.rubric_candidates import description_without_discernment

        base = description_without_discernment(base)
    if binding is not None:
        # The rubric is generic; the binding, not the base scenario_id, names the scenario.
        data = bind_derivation(data, binding)
    elif data["scenario_id"] != base.specification["scenario_id"]:
        raise RubricError("derivation_scenario_mismatch")
    tiers = read_json(_pin(root, data["tiers"], receipts))
    value = thaw(base.specification)
    value.update(revision=data["revision"], owner_locks=data["owner_locks"], derivation=data)
    policies = thaw(base.policies)
    if "protected_match" in data:
        policies["evidence"]["protected_match"] = data["protected_match"]
    if binding is not None:
        value["scenario_id"] = binding.specification["scenario_id"]
    known = {row["id"]: row for row in value["items"] + value["gates"]}
    reserved = reserved_cell_fields(value)
    statuses = {
        dim: set(base.inventory(must_not_share=True)["scored"][dim])
        | set(base.inventory(must_not_share=True)["substeps"][dim])
        | set(base.inventory()["faults"][dim])
        for dim in base.inventory()["scored"]
    }
    outputs = set()
    for row in data["items"]:
        name, dim = row["id"], row["dimension"]
        if "judge" in row:
            compile_item(base, value, policies, data, row, root, receipts, tiers, dimensions)
            outputs.add(name)
            continue
        if name in known or name in outputs:
            raise RubricError("derivation_duplicate_id")
        outputs.add(name)
        references = [row["source"]]
        if row["reduce"] == "hand_fix":
            references.append(row["exclude_source"])
        if any(
            ref not in value["sources"] or value["sources"][ref]["dimension"] != dim
            for ref in references
        ):
            raise RubricError("derivation_source")
        if row["unknown_from"] not in statuses[dim]:
            raise RubricError("derivation_unknown_source")
        source = value["sources"][row["source"]]
        expected = "named_check" if row["reduce"] == "named_basis" else "fact_rows"
        if source["kind"] != expected:
            raise RubricError("derivation_source_kind")
        if (
            row["reduce"] == "hand_fix"
            and value["sources"][row["exclude_source"]]["wire"] != source["wire"]
        ):
            raise RubricError("derivation_exclusion_kind")
        value["items"].append(
            dict(row, reduce=dict(kind=row["reduce"]), kind="binary", activation="always")
        )
    gates = {row["id"]: row for row in value["gates"]}
    if not set(data["remove_gates"]) <= gates.keys():
        raise RubricError("derivation_removed_gate")
    if any(gates[name]["effect"]["kind"] != "block_level_5" for name in data["remove_gates"]):
        raise RubricError("derivation_removed_gate")
    for row in data["gap_flags"]:
        gate = gates.get(row["fault"])
        if (
            gate is None
            or gate["dimension"] != row["dimension"]
            or gate["source"] != row["source"]
            or row["fault"] in data["remove_gates"]
            or row["blocking"] not in row["suffixes"].values()
        ):
            raise RubricError("derivation_gap_fault")
        for field in row["suffixes"].values():
            if field in reserved:
                raise RubricError("derivation_output_collision")
            if field in outputs or field in known or field in value["sources"]:
                raise RubricError("derivation_duplicate_id")
            outputs.add(field)
    for row in data["code_flags"]:
        if row["field"] in reserved:
            raise RubricError("derivation_output_collision")
        if row["field"] in outputs or row["field"] in known or row["field"] in value["sources"]:
            raise RubricError("derivation_duplicate_id")
        outputs.add(row["field"])
    # L521: the gate effect is data per gate; "information" keeps the fault in the output
    # and out of the level 5 rule.
    changed = [row["gate"] for row in data.get("gate_effects", ())]
    if len(changed) != len(set(changed)) or any(
        name not in gates
        or name in data["remove_gates"]
        or gates[name]["effect"]["kind"] != "block_level_5"
        for name in changed
    ):
        raise RubricError("derivation_gate_effect")
    for row in data.get("gate_effects", ()):
        gates[row["gate"]]["effect"] = dict(row["effect"])
    value["gates"] = [r for r in value["gates"] if r["id"] not in data["remove_gates"]]
    value["migrations"]["retired_ids"].extend(data["remove_gates"])
    # Graded step ids are item_statuses keys too.
    steps = {
        step["id"]
        for item in value["items"]
        if item["kind"] == "graded"
        for step in item["reduce"]["steps"]
    }
    for row in data.get("code_faults", ()):
        if row["id"] in reserved:
            raise RubricError("derivation_output_collision")
        if (
            row["id"] in outputs
            or row["id"] in known
            or row["id"] in steps
            or row["id"] in value["sources"]
            or row["id"] in value["migrations"]["retired_ids"]
        ):
            raise RubricError("derivation_duplicate_id")
        outputs.add(row["id"])
        value["gates"].append(dict(row))
    if "level_rule" in data:
        _validate_level_rule(data["level_rule"])
        if data["level_rule"]["floor"] != value["level_rule"]["floor"]:
            raise RubricError("derivation_level_floor")
        value["level_rule"] = deepcopy(data["level_rule"])
    from aiw_scoring.tiers import validate_tiers

    # The extra IDs are calibrated elsewhere. No inferred shares or provenance.
    expected = set(base.tiers) | {row["id"] for row in data["items"]}
    if not isinstance(tiers, dict) or set(tiers) != expected:
        raise RubricError("derivation_tier_inventory")
    validate_tiers(base, tiers, named={row["id"] for row in data["items"]})
    value["calibration"]["tier_ids"] = list(tiers)
    value["calibration"]["final_tiers"] = data["tiers"]
    for row in data["items"]:
        value["calibration"]["initial_tiers"][row["id"]] = tiers[row["id"]]
    from aiw_scoring.rubric_selection import check_declared_rows, select_items

    select_items(value, set(data.get("exclude_items", ())), dimensions)
    check_declared_rows(value["items"] + value["gates"], dimensions)
    base = scoring_base(base, value)
    receipts.update(base.receipts)
    return replace(
        base,
        specification=_freeze(value),
        policies=_freeze(policies),
        tiers=_freeze(tiers),
        receipts=_freeze(receipts),
        sha256=hashlib.sha256(raw).hexdigest(),
        base=base,
        binding=binding,
    )
