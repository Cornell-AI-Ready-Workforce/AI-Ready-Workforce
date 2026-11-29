"""Admission checks selected by source wire, membership and filter contracts."""

import re


def _dimension(sources):
    return next(row["dimension"] for row in sources.values() if row["dimension"] != "all")


def _membership_sources(sources):
    # These ordered phases are the validation protocol, not source declaration
    # order. Sources within a phase retain their declared order.
    phases = {
        "description": ("material_gaps",),
        "delegation": ("open_choices",),
        "discernment": ("things_and_requirements",),
        "diligence": ("check_items", "must_not_share", "edit_ties"),
    }[_dimension(sources)]
    return [
        (field, row)
        for phase in phases
        for field, row in sources.items()
        if row["membership"] == phase
    ] + [(field, row) for field, row in sources.items() if row["membership"] not in phases]


def membership_errors(sources, data, facts):
    things = {
        item["id"] for group in facts.get("things_that_matter", []) for item in group["items"]
    }
    things.update(item["id"] for item in facts.get("requirements", []))
    external = {entry["id"] for entry in facts.get("sources", [])}
    errors = []

    def check(field, value, allowed):
        if value not in allowed:
            errors.append(dict(field=field, error="unknown_item_id"))

    for field, row in _membership_sources(sources):
        membership = row["membership"]
        if membership == "none":
            continue
        if membership == "check_items":
            for i, entry in enumerate(data[field]):
                for j, item in enumerate(entry["items"]):
                    check(
                        f"{field}.{i}.items.{j}",
                        item["item"] if isinstance(item, dict) else item,
                        things,
                    )
            continue
        if membership == "edit_ties":
            for i, entry in enumerate(data[field]):
                check(f"{field}.{i}.tie", entry["tie"], things | external | {"brief", None})
                if (entry["effect"] in ("neither", "unreadable")) != (entry["tie"] is None):
                    errors.append(dict(field=f"{field}.{i}.tie", error="hand_edit_tie_mismatch"))
            continue
        key, allowed = (
            ("item", things)
            if membership == "things_and_requirements"
            else ("id", set(facts["material_gaps"]))
            if membership == "material_gaps"
            else ("id", {entry["id"] for entry in facts[membership]})
        )
        seen = set()
        for i, entry in enumerate(data[field]):
            value = entry[key]
            check(f"{field}.{i}.{key}", value, allowed)
            if row["unique"] and value in seen:
                errors.append(dict(field=f"{field}.{i}.{key}", error="duplicate_facts_id"))
            seen.add(value)
    return errors


def _person(act, allowed, context):
    prefixes = {
        "M": {"person_message", "person_answer"},
        "R": {"person_edit", "person_restore"},
        "F": {"opened", "viewed", "added_to_chat", "removed_from_chat"},
        "D": {"deliverable_choice"},
        "S": {"submission"},
        "A": {"ai_message"},
    }
    kinds = set(allowed) & prefixes.get(act[:1], set())
    if "ai_revision" in allowed and act.startswith("R"):
        kinds.add("ai_revision")
    return bool(act) and context["act_kinds"].get(act) in kinds


def _actor_sources(spec, sources):
    phases = {
        "description": ("act_ids", "writes", "requests", "faults"),
        "delegation": ("act_rows", "faults", "reassignments", "choices"),
        "discernment": ("act_rows", "issues", "actor_faults", "membership_faults"),
        "diligence": ("named_checks", "act_rows", "removals", "hand_edits"),
    }[_dimension(sources)]

    def phase(row):
        if row["wire"] == "faults" and _dimension(sources) == "discernment":
            kinds = {spec.policies["filters"][name]["kind"] for name in row["filters"]}
            return "membership_faults" if "membership" in kinds else "actor_faults"
        return row["wire"]

    return [
        (field, row)
        for category in phases
        for field, row in sources.items()
        if phase(row) == category
    ] + [(field, row) for field, row in sources.items() if phase(row) not in phases]


def actor_errors(spec, sources, data, context):
    errors = []
    packet_ids = context.get("packet_ids", context["act_positions"])

    def actor(field, act, allowed):
        if act in packet_ids and not _person(act, allowed, context):
            errors.append(dict(field=field, error="person_act_kind"))

    for field, row in _actor_sources(spec, sources):
        filters = [spec.policies["filters"][name] for name in row["filters"]]
        for policy in filters:
            if policy["kind"] == "actor":
                allowed = policy["allow"]
                if row["wire"] == "act_ids":
                    for i, act in enumerate(data[field]):
                        actor(f"{field}.{i}", act, allowed)
                elif row["wire"] == "writes":
                    for i, act in enumerate(data[field]["acts"]):
                        actor(f"{field}.acts.{i}", act, allowed)
                elif row["wire"] == "choices":
                    for i, entry in enumerate(data[field]):
                        for name in row["citations"]:
                            for act in entry[name]:
                                actor(f"{field}.{i}.{name}", act, allowed)
                elif row["wire"] not in ("pairs", "markers", "integer", "flag"):
                    key = "raised_by" if row["wire"] == "issues" else "act"
                    for i, entry in enumerate(data[field]):
                        actor(f"{field}.{i}.{key}", entry[key], allowed)
            elif policy["kind"] == "citation_prefix" and policy["nonempty"]:
                for i, entry in enumerate(data[field]):
                    refs = entry["acts"]
                    if not refs or any(
                        not re.fullmatch("[" + "".join(policy["allow"]) + r"]\d+", act)
                        for act in refs
                    ):
                        errors.append(
                            dict(field=f"{field}.{i}.acts", error="material_gap_act_kind")
                        )
            elif policy["kind"] == "membership":
                for i, entry in enumerate(data[field]):
                    if (
                        not re.fullmatch(policy["prefix"] + r"\d+", entry["act"])
                        or entry["act"] not in context[policy["collection"]]
                    ):
                        errors.append(
                            dict(field=f"{field}.{i}.act", error="standing_wrong_not_present_final")
                        )
    return errors


def _issues(field, entries, context):
    errors = []
    positions, failures = context["act_positions"], context["failed_turns"]
    for i, entry in enumerate(entries):
        raised, closed, failed = (entry[key] for key in ("raised_by", "closed_by", "failed_turn"))
        for name, act in (("raised_by", raised), ("closed_by", closed)):
            if act not in ("open", "unknown") and act not in positions:
                errors.append(dict(field=f"{field}.{i}.{name}", error="unknown_closure_act"))
        unknown = closed == "unknown"
        message = failures.get(failed)
        if (unknown != (failed is not None)) or (
            unknown
            and (
                context["case"] != 2
                or failed not in failures
                or failed not in positions
                or message not in positions
                or raised not in positions
                or positions[message] < positions[raised]
            )
        ):
            errors.append(dict(field=f"{field}.{i}", error="invalid_issue_state"))
    return errors


def semantic_errors(spec, sources, data, facts, context, allowed):
    errors = []
    positions, code = context["act_positions"], context["code_facts"]
    items = spec.specification["items"]
    before = {
        item["source"]
        for item in items
        if any(
            spec.policies["filters"][name].get("side") == "before"
            and sources.get(item["source"], {}).get("wire") == "act_rows"
            for name in item["filters"]
        )
    }
    for field, row in sources.items():
        if (
            row["wire"] in ("named_checks", "removals")
            or field in before
            or (row["wire"] == "act_rows" and any("basis" in entry for entry in data[field]))
        ):
            for i, entry in enumerate(data[field]):
                if entry["act"] not in positions:
                    errors.append(dict(field=f"{field}.{i}.act", error="missing_act_position"))
    for field, row in sources.items():
        value, wire = data[field], row["wire"]
        if wire == "writes":
            if (value["answer"] == "yes") != bool(value["acts"]):
                errors.append(dict(field=field, error="instruction_answer_mismatch"))
        elif wire == "requests" and context["case"] == 1 and value:
            errors.append(dict(field=field, error="ai_turn_failed_description_requests"))
        elif wire == "reassignments":
            fails = {
                entry["act"]
                for dependency in row.get("depends_on", ())
                for entry in data[dependency]
            }
            for i, entry in enumerate(value):
                after, act = entry["after"], entry["act"]
                if after not in fails | set(context["failed_turns"]):
                    errors.append(dict(field=f"{field}.{i}.after", error="unknown_ai_failure"))
                elif (
                    after not in positions
                    or act not in positions
                    or positions[after] >= positions[act]
                ):
                    errors.append(dict(field=f"{field}.{i}.act", error="reassign_before_failure"))
        elif wire == "issues":
            errors.extend(_issues(field, value, context))
        for name in row["filters"]:
            policy = spec.policies["filters"][name]
            if policy["kind"] == "citation_prefix" and not policy["nonempty"]:
                if any(entry["act"][:1] not in policy["allow"] for entry in value):
                    errors.append(dict(field=field, error="failure_not_ai_message"))
    bases = set(spec.policies["evidence"]["basis"]) - {"sources_id", "file_open_id"}
    if "sources_id" in spec.policies["evidence"]["basis"]:
        bases.update(entry["id"] for entry in facts["sources"])
    if "file_open_id" in spec.policies["evidence"]["basis"]:
        bases.update(ref for ref in allowed if re.fullmatch(r"F\d+", ref))
    for field, row in sources.items():
        if row["wire"] in ("named_checks", "act_rows"):
            for i, entry in enumerate(data[field]):
                if "basis" in entry and entry["basis"] not in bases:
                    errors.append(dict(field=f"{field}.{i}.basis", error="invalid_check_basis"))
    for field, row in sources.items():
        if row["complete"] != "eligible_hand_edits":
            continue
        expected = {act for acts in code["edits_after_ai"].values() for act in acts}
        actual = [entry["act"] for entry in data[field]]
        missing = code.get("missing_edit_bodies", {})
        for i, entry in enumerate(data[field]):
            if (entry["effect"] == "unreadable") != (entry["act"] in missing):
                errors.append(
                    dict(field=f"{field}.{i}.effect", error="hand_edit_readability_mismatch")
                )
        if (not code.get("diligence_unknown_reasons") and set(actual) != expected) or len(
            actual
        ) != len(set(actual)):
            errors.append(dict(field=field, error="hand_edits_incomplete"))
    return errors
