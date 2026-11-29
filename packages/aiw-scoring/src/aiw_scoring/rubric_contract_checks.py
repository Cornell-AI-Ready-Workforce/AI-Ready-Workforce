"""Reject declarative controls whose non-default semantics are not implemented.

These are capability checks, independent of any legacy scenario inventory.
Singleton schema enums already reject alternative algorithms. Annotation
references remain authenticated even when they do not select executable text.
"""

from aiw_scoring.rubric import RubricError, read_json


def _require(value, expected, field):
    if value != expected:
        raise RubricError(f"unsupported_contract_value: {field}")


def _wire_fields(data, templates):
    result = {}
    for row in data["templates"]:
        if row["kind"] == "wire":
            document = read_json(templates[row["id"]])
            for name, field in document["properties"].items():
                result[name] = (document, field)
        elif row["kind"] == "generation":
            plan = read_json(templates[row["id"]])
            for section in plan["schema_sections"]:
                definition = section["definition"]
                start, end = definition["range"]
                document = read_json(templates[definition["template"]][start:end])
                result[section["field"]] = (document, document)
    return result


def _citations(document, field, path=""):
    while "$ref" in field:
        pointer = field["$ref"]
        if not pointer.startswith("#/"):
            raise RubricError("external_wire_reference")
        field = document
        for part in pointer.split("/")[1:]:
            field = field[part.replace("~1", "/").replace("~0", "~")]
    if field.get("type") == "array":
        child = field["items"]
        if not path and child.get("type") == "string":
            return ["self"]
        return _citations(document, child, path)
    names = {
        "acts",
        "act",
        "after",
        "ai_act",
        "person_act",
        "decided_by",
        "handed_with_basis",
        "raised_by",
        "closed_by",
        "failed_turn",
        "items.reported_by",
        "items.closed_by",
        "ref",
    }
    result = []
    for key, child in field.get("properties", {}).items():
        joined = f"{path}.{key}" if path else key
        if joined in names:
            result.append(joined)
        else:
            result.extend(_citations(document, child, joined))
    return result


def _source_controls(data, policies, templates):
    fields = _wire_fields(data, templates)
    for name, row in data["sources"].items():
        wire = row["wire"]
        if wire != "choices":
            expected = (
                ["self"]
                if wire == "act_ids"
                else ["acts"]
                if wire == "writes"
                else _citations(*fields[name])
                if row["origin"] == "judge"
                else []
            )
            _require(row["citations"], expected, f"sources.{name}.citations")
        if row["membership"] in ("none", "check_items", "edit_ties"):
            expected = wire == "markers" or row["membership"] == "edit_ties"
            _require(row["unique"], expected, f"sources.{name}.unique")
        relations = []
        timed = []
        for reference in row["filters"]:
            policy = policies["filters"][reference]
            if policy["kind"] == "actor" and wire in ("pairs", "markers", "integer", "flag"):
                raise RubricError(f"unsupported_contract_value: sources.{name}.actor_filter")
            if policy["kind"] == "relation":
                relations.append(policy["rule"])
            if policy["kind"] == "timing":
                timed.append(reference)
        expected = (
            "ai_then_person"
            if wire == "pairs"
            else "failure_then_reassignment"
            if wire == "reassignments"
            else "issue_closure"
            if row["kind"] == "issue_chain"
            else "named_check_chain"
            if row["kind"] == "named_check"
            else None
        )
        _require(relations, [expected] if expected else [], f"sources.{name}.relations")
        timing = (
            "final_read"
            if row.get("code_rule") == "final_file_access"
            else "after_protected"
            if row["origin"] == "judge" and row["kind"] == "protected_content"
            else None
        )
        _require(timed, [timing] if timing else [], f"sources.{name}.timing")


def _initial_tiers(data, historical):
    if not isinstance(historical, dict) or not historical:
        raise RubricError("invalid_historical_tiers")
    for key, row in historical.items():
        if (
            not isinstance(key, str)
            or not isinstance(row, dict)
            or set(row) != {"tier", "guess"}
            or row["tier"] not in ("easy", "medium", "hard")
            or type(row["guess"]) is not bool
        ):
            raise RubricError("invalid_historical_tiers")
    first, changed, final = data["calibration"]["stages"]
    for key, row in data["calibration"]["initial_tiers"].items():
        if key in historical:
            _require(row, historical[key], f"initial_tiers.{key}")
        elif key in changed["items"]:
            continue
        elif key in final["items"]:
            _require(row, dict(tier="pending", guess=True), f"initial_tiers.{key}")
        else:
            raise RubricError("unsupported_contract_value: initial_tiers.missing_history")


def check_consumers(data, policies, templates, historical, *, candidates_contract=None):
    _initial_tiers(data, historical)
    for row in data["templates"]:
        if row["kind"] == "wire":
            continue
        owners = {
            section["dimension"]
            for plan in data["templates"]
            if plan["kind"] == "generation"
            for section in read_json(templates[plan["id"]])["schema_sections"]
            if row["id"] in (section["definition"]["template"], section["description"]["template"])
        }
        if row["kind"] == "library" and not owners:
            raise RubricError("generation_source_inventory")
        expected = next(iter(owners)) if len(owners) == 1 else "all"
        if candidates_contract is not None and row["pin"] in (
            candidates_contract["template"], candidates_contract["rows"]
        ):
            expected = candidates_contract["dimension"]
        _require(row["dimension"], expected, f"templates.{row['id']}.dimension")
    for binding in data["facts_bindings"]:
        # B2: a scenario binding without a calculations block has no rows to check.
        for calculation in binding.get("calculations", ()):
            _require(calculation["to_field"], calculation["from_field"], "calculations.to_field")
    for row in data["items"]:
        if row["reduce"]["kind"] not in {
            "nonempty",
            "instruction",
            "any_decided",
            "any_handed",
            "named_nonempty",
            "any_opened",
            "all_opened",
            "edit_precedence",
            "any_protected",
            "graded_steps",
        }:
            raise RubricError("unsupported_contract_value: item.reduce")
        for reference in row["filters"]:
            policy = policies["filters"][reference]
            if policy["kind"] != "timing" or policy["boundary"] != "first_ai_revision_per_file":
                raise RubricError("unsupported_contract_value: item.filters")
            canonical = "before_file" if policy["side"] == "before" else "after_file"
            _require(policy, policies["filters"][canonical], "item.timing_filter")
    for row in data["records"]:
        kind = row["reduce"]["kind"]
        if kind not in {
            "copy",
            "request_counts",
            "check_chains",
            "correction",
            "flag",
            "certainty",
        }:
            raise RubricError("unsupported_contract_value: record.reduce")
        if kind == "request_counts":
            _require(len(row["fields"]), 1, "record.request_count_fields")
        if kind in ("flag", "certainty"):
            _require(row["fields"], [row["source"]], "record.annotation_fields")
            expected = "flag" if kind == "flag" else "integer"
            _require(data["sources"][row["source"]]["wire"], expected, "record.annotation_source")
        if kind in ("flag", "certainty") or (kind == "copy" and row["fields"] == [row["source"]]):
            source = data["sources"][row["source"]]
            for key in ("dimension", "activation"):
                _require(row[key], source[key], f"record.passthrough_{key}")
        if kind == "correction":
            # Corrections are generated by source protocols, not by this row.
            # The row selects output fields; its source is a fixed annotation.
            protected = {"early_unshared_removals", "unshared_early"}
            expected = "dil_unshared_removals" if set(row["fields"]) <= protected else "corrections"
            _require(row["source"], expected, "record.correction_source")
    for row in data["calibration"]["stages"]:
        if row["id"] == "A":
            _require(row["method"], "inherit_and_remap", "calibration.A.method")
        else:
            _require(row["source"], data["revision"], "calibration.B.source")
    for index in (0, 2):
        _require(data["calibration"]["stages"][index]["pending"], [], "calibration.pending")
    _require(
        data["reliability"]["diagnostics"],
        [
            "raw_agreement",
            "item_agreement",
            "word_rho",
            "exact_only_rho",
            "bootstrap_rho",
            "cutoff_occupancy",
        ],
        "reliability.diagnostics",
    )
    _require(
        policies["evidence"]["edit_effect_order"],
        ["adds_error", "unreadable", "improves", "not_applicable"],
        "evidence.edit_effect_order",
    )
    for key in ("aggregation", "fallback"):
        expected = "each_file" if key == "aggregation" else "none"
        _require(policies["filters"]["final_read"][key], expected, f"final_read.{key}")
    _require(
        policies["filters"]["after_protected"],
        dict(
            kind="timing",
            boundary="first_protected_presence",
            side="after",
            aggregation="each_file",
            fallback="none",
            before_submission=False,
        ),
        "after_protected",
    )
    _source_controls(data, policies, templates)
