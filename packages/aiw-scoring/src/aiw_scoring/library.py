"""Build-time rubric library, frozen hashes, catalogue and offline export."""

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path

from aiw_scoring.binding_resolution import resolve_binding, shipped_pins
from aiw_scoring.library_checks import check_entry_selection, entry_context
from aiw_scoring.library_layout import refine
from aiw_scoring.library_runtime import CANDIDATE_DRAFTS
from aiw_scoring.library_selection import gate_parents
from aiw_scoring.rubric import DIMENSIONS, RubricError, load_package_rubric, read_json
from aiw_scoring.rubric_generation import generation_plan, selected_bytes
from aiw_scoring.rubric_schemas import generate_schemas, wire_schema

HASH_FIELDS = (
    "item", "judge_sources", "schema_fields", "trigger", "tier",
)
KINDS = {"binary", "graded_step", "gate", "code_fault"}


def plain(value):
    """Turn immutable compiled mappings and tuples into ordinary JSON values."""
    if isinstance(value, Mapping):
        return {key: plain(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(child) for child in value]
    return value


def canonical(value) -> bytes:
    return json.dumps(plain(value), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True, allow_nan=False).encode("ascii")


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def library_root() -> Path:
    return Path(str(files("aiw_scoring").joinpath("schemas/library")))


def shipped_rubric():
    pins = shipped_pins("study1")
    return resolve_binding("study1", binding_sha256=pins["binding_sha256"],
                           facts_sha256=pins["facts_sha256"]).rubric


def snapshot_rubric(snapshot):
    """Load the engine named by the snapshot; check_snapshot verifies its digest."""
    pin = snapshot["engine_rubric"]
    prefix = "src/aiw_research/schemas/rubrics/"
    if not pin["file"].startswith(prefix):
        raise RubricError("library_engine_rubric_pin_mismatch")
    if snapshot["id"] in CANDIDATE_DRAFTS:
        from aiw_scoring.scenario_binding import load_package_binding

        package = files("aiw_scoring")
        outside = {f"rating/facts-sheet-v1-task{task}.json":
                   package.joinpath(f"rating/facts-sheet-v1-task{task}.json").read_bytes()
                   for task in (1, 2)}
        draft = CANDIDATE_DRAFTS[snapshot["id"]]
        binding = load_package_binding(
            f"{prefix}study1-binding-d{draft}.json", outside_pins=outside)
        return load_package_rubric(
            pin["file"].removeprefix(prefix), outside_pins={}, binding=binding)
    pins = shipped_pins("study1")
    resolved = resolve_binding("study1", binding_sha256=pins["binding_sha256"],
                               facts_sha256=pins["facts_sha256"])
    return load_package_rubric(
        pin["file"].removeprefix(prefix), outside_pins={}, binding=resolved.binding
    )


def load_entries(root: Path | None = None, *, snapshot=None) -> dict[str, dict]:
    directory = (root or library_root()) / "entries"
    entries = {}
    for path in sorted(directory.glob("*.json")):
        try:
            entry = read_json(path.read_bytes())
        except RubricError as exc:
            raise RubricError(f"library_entry_invalid:{path.stem}:{exc}") from exc
        with entry_context(path.stem):
            from aiw_scoring.library_bodies import resolve_body

            entry = resolve_body(entry, snapshot)
            if entry is None:
                continue
            if entry["id"] != path.stem or entry["id"] in entries:
                raise RubricError(f"library_entry_id_invalid:{path.stem}")
            if entry["dimension"] not in DIMENSIONS or entry["kind"] not in KINDS:
                raise RubricError(f"library_entry_shape_invalid:{path.stem}")
            entries[entry["id"]] = entry
    if not entries:
        raise RubricError("library_entries_missing")
    return entries


def load_snapshot(name: str = "s1", root: Path | None = None) -> dict:
    root = root or library_root()
    directory = root / "snapshots"
    if Path(name).name != name or not (directory / f"{name}.json").is_file():
        raise RubricError("unit_library_snapshot_unknown")
    document = (directory / f"{name}.json").read_bytes()
    snapshot = read_json(document)
    if snapshot["id"] != name:
        raise RubricError("unit_library_snapshot_unknown")
    production = read_json((directory / "production-pins.json").read_bytes()).get(name)
    if production is not None:
        pin = production["snapshot"]
        if (not production["unit_label"] or pin["block"] != "document"
                or Path(pin["file"]).name != f"{name}.json"):
            raise RubricError("library_snapshot_production_pin_invalid")
        if sha(document) != pin["sha256"]:
            raise RubricError(f"library_snapshot_frozen_edit:{name}")
    pin = snapshot["layout_pin"]
    if Path(pin["file"]).name != pin["file"]:
        raise RubricError("library_layout_pin_invalid")
    raw = (directory / pin["file"]).read_bytes()
    if sha(raw) != pin["sha256"]:
        raise RubricError("library_layout_hash_mismatch")
    snapshot["layout"] = read_json(raw)
    return snapshot


def entry_pieces(entry, snapshot, spec) -> list[tuple[str, int, bytes]]:
    sources = set(entry["judge_sources"])
    return [
        (dimension, index, selected_bytes(spec, piece["section"]))
        for dimension, pieces in snapshot["layout"].items()
        for index, piece in enumerate(pieces)
        if ((dimension in snapshot.get("fixed_dimensions", ()) and dimension == entry["dimension"])
            or sources.intersection(piece["owners"]) or piece.get("not_owner") in sources)
    ]


def entry_properties(entry, spec) -> dict:
    # Both conditional variants remain pinned by the generation plan. A property's
    # definition is identical in both variants; the active variant includes dil_4.
    schemas = generate_schemas(spec, {"must_not_share": [{}]})
    props = wire_schema(schemas[entry["dimension"]])["properties"]
    return {name: props[name] for name in entry["schema_fields"]}


def item_definition(entry, snapshot) -> dict:
    if entry["kind"] == "graded_step":
        return snapshot["graded_parents"][entry["parent_id"]]
    return entry["item"]


def resolved_policy(entry, snapshot, spec) -> dict:
    row = item_definition(entry, snapshot)
    names = set(entry["policy"]["sources"]) | set(entry["judge_sources"])
    sources = {name: spec.specification["sources"][name] for name in sorted(names)}
    filters = set(row.get("filters", ()))
    filters.update(name for source in sources.values() for name in source["filters"])
    unknown = row.get("unknown_policy")
    return dict(
        sources=sources,
        filters={name: spec.policies["filters"][name] for name in sorted(filters)},
        unknown=spec.policies["unknown_policies"][unknown] if unknown else None,
        tier_profiles={name: spec.policies["item_profiles"][name]
                       for name in entry["policy"]["tier_profiles"]},
        evidence=spec.policies["evidence"],
    )


def gate_rules(entry, spec) -> dict:
    if entry["kind"] not in {"gate", "code_fault"}:
        return {}
    rules = spec.specification["derivation"]
    found = {}
    for section, key in (("gap_flags", "fault"), ("gate_effects", "gate"),
                         ("code_faults", "id")):
        matches = [row for row in rules.get(section, ()) if row[key] == entry["id"]]
        if matches:
            found[section] = matches
    faults = [row for row in rules["description_contract"]["faults"]
              if row["id"] == entry["id"]]
    if faults:
        found["description_faults"] = faults
    return found


def item_hash(entry, snapshot, spec=None) -> str:
    spec = spec or snapshot_rubric(snapshot)
    payload = {key: entry[key] for key in HASH_FIELDS}
    if entry["dimension"] in snapshot.get("fixed_dimensions", ()):
        payload["candidates_contract"] = spec.specification["derivation"]["candidates_contract"]
    payload["resolved_policy"] = resolved_policy(entry, snapshot, spec)
    payload["gate_rules"] = gate_rules(entry, spec)
    if entry["kind"] == "graded_step":
        payload["parent_id"] = entry["parent_id"]
        payload["kind"] = entry["kind"]
        payload["points_per_step"] = entry["points_per_step"]
        payload["parent_policy"] = item_definition(entry, snapshot)
    payload["owned_pieces"] = [
        {"dimension": dim, "index": index, "sha256": sha(raw)}
        for dim, index, raw in entry_pieces(entry, snapshot, spec)
    ]
    payload["owned_schema_properties"] = {
        name: canonical(prop).decode("ascii")
        for name, prop in entry_properties(entry, spec).items()
    }
    return sha(canonical(payload))


def check_status(entry) -> None:
    status = entry["status"]
    if status not in {"core", "candidate", "scenario_only", "library", "held"}:
        raise RubricError(f"library_status_invalid:{entry['id']}")
    records = entry["passes"]
    if not isinstance(records, list) or any(
        not isinstance(row, dict) or row.keys() != {"scenario", "unit_label", "lock"}
        or any(not isinstance(value, str) or not value.strip() for value in row.values())
        for row in records
    ):
        raise RubricError(f"library_pass_invalid:{entry['id']}")
    scenarios = entry["scenarios"]
    passed = {row["scenario"] for row in records}
    if len(set(scenarios)) != len(scenarios):
        raise RubricError(f"library_scenarios_passes_mismatch:{entry['id']}")
    if status == "library" and (
        len(set(scenarios)) < 2 or not set(scenarios) <= passed
    ):
        raise RubricError(f"library_status_requires_two_scenario_passes:{entry['id']}")
    if set(scenarios) != passed:
        raise RubricError(f"library_scenarios_passes_mismatch:{entry['id']}")


def rebuild_inputs(entries, snapshot) -> dict:
    """Rebuild engine rows and card tables from entry data, preserving engine order."""
    rows: dict[str, dict] = {}
    gates: dict[str, dict] = {}
    ordered = [entries[key] for key in snapshot["entry_order"]]
    for entry in ordered:
        if entry["kind"] == "graded_step":
            parent = entry["parent_id"]
            if parent not in rows:
                header = snapshot["graded_parents"][parent]
                rows[parent] = plain(header)
                rows[parent]["reduce"]["steps"] = []
            rows[parent]["reduce"]["steps"].append(entry["item"])
            if entry["points_per_step"] != rows[parent]["reduce"]["points_per_step"]:
                raise RubricError(f"library_graded_points_mismatch:{entry['id']}")
            continue
        target = gates if entry["kind"] in {"gate", "code_fault"} else rows
        row = entry["item"]
        if row["id"] in target and target[row["id"]] != row:
            raise RubricError(f"library_shared_row_mismatch:{row['id']}")
        target[row["id"]] = row
    field_items: dict[str, list[str]] = {}
    chains = []
    for entry in ordered:
        for field in entry["policy"]["field_items"]:
            field_items.setdefault(field, []).append(entry["id"])
        if entry["chain"] is not None and entry["chain"] not in chains:
            chains.append(entry["chain"])
    return dict(
        items=[rows[key] for key in snapshot["item_order"]],
        gates=[gates[key] for key in snapshot["gate_order"]],
        tiers={e["id"]: e["tier"] for e in ordered if e["tier"] is not None},
        questions={
            e["id"]: {"question": e["question"], "source": e["policy"]["question_source"]}
            for e in ordered if e["question"] is not None
        },
        field_items=field_items,
        chains=[chain["items"] for chain in sorted(chains, key=lambda row: row["order"])],
        focus=[e["id"] for e in ordered if e["focus"]],
    )


def check_snapshot(entries, snapshot, spec=None) -> None:
    spec = spec or snapshot_rubric(snapshot)
    if spec.sha256 != snapshot["engine_rubric"]["sha256"]:
        raise RubricError("library_engine_rubric_pin_mismatch")
    if sha(spec.templates["generation"]) != snapshot["generation_plan"]["sha256"]:
        raise RubricError("library_generation_pin_mismatch")
    if set(entries) != set(snapshot["items"]) or set(entries) != set(snapshot["entry_order"]):
        raise RubricError("library_snapshot_inventory_mismatch")
    wires = generate_schemas(spec, {"must_not_share": [{}]})
    for key, entry in entries.items():
        with entry_context(key):
            check_entry_selection(entry, spec, wires)
            if item_hash(entry, snapshot, spec) != snapshot["items"][key]:
                raise RubricError(f"library_item_hash_mismatch:{key}")
            resolved = resolved_policy(entry, snapshot, spec)
            for field in ("sources", "filters", "unknown", "evidence"):
                if canonical(entry["policy"][field]) != canonical(resolved[field]):
                    raise RubricError(f"library_policy_body_mismatch:{key}:{field}")
    judge = {key for key, source in spec.specification["sources"].items()
             if source["origin"] == "judge"}
    if canonical(snapshot["layout"]) != canonical(refine(spec, judge)):
        raise RubricError("library_layout_mismatch")
    for dimension in generation_plan(spec)["dimensions"]:
        dim = dimension["dimension"]
        properties = {
            field: [] if field in snapshot["frame_sources"] else [field]
            for field in wires[dim]["properties"]
        }
        if dim in snapshot.get("fixed_dimensions", ()):
            from aiw_scoring.library_assembly import schemas

            row_wire = schemas(spec, {"must_not_share": [{}]}, rows=True)[dim]
            properties = dict.fromkeys(row_wire["properties"], [])
            expected = {"wire": "candidates_rows", "properties": properties}
        else:
            expected = {"wire": dimension["wire"], "properties": properties}
        if snapshot["schema_layout"].get(dim) != expected:
            raise RubricError(f"library_schema_layout_mismatch:{dim}")
    built = rebuild_inputs(entries, snapshot)
    for key in ("items", "gates"):
        if canonical(built[key]) != canonical(spec.specification[key]):
            raise RubricError(f"library_engine_inputs_mismatch:{key}")
    expected_tiers = ({key: value for key, value in spec.tiers.items() if key in built["tiers"]}
                      if snapshot.get("fixed_dimensions") else spec.tiers)
    if canonical(built["tiers"]) != canonical(expected_tiers):
        raise RubricError("library_engine_inputs_mismatch:tiers")


def catalogue(entries, snapshot, spec):
    from aiw_scoring.library_catalogue import catalogue as render

    return render(entries, snapshot, spec)


def export_library(entries, snapshot, spec) -> dict:
    check_snapshot(entries, snapshot, spec)
    for entry in entries.values():
        with entry_context(entry["id"]):
            check_status(entry)
    rows = []
    for key in snapshot["entry_order"]:
        entry = entries[key]
        with entry_context(key):
            row = {field: entry[field] for field in (
                "id", "name", "dimension", "kind", "status", "question", "opportunity_need",
                "trigger",
            )}
            row["parent"] = (entry["parent_id"] if entry["kind"] == "graded_step"
                             else gate_parents(snapshot).get(key))
            row["pieces"] = [dict(
                text=raw.decode("utf-8"), dimension=dimension,
                activation=snapshot["layout"][dimension][index]["section"]["when"],
            ) for dimension, index, raw in entry_pieces(entry, snapshot, spec)]
            rows.append(row)
    return dict(snapshot={key: snapshot[key] for key in ("id", "layout_pin", "items")},
                entries=rows)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check")
    cat = commands.add_parser("catalogue")
    mode = cat.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    cat.add_argument("--output", type=Path)
    export = commands.add_parser("export")
    for command in (check, cat, export):
        command.add_argument("--snapshot", default="s3")
    args = parser.parse_args(argv)
    try:
        if args.command == 'catalogue' and args.snapshot not in ('s2', *CANDIDATE_DRAFTS):
            raise RubricError('library_catalogue_snapshot_unsupported')
        snapshot = load_snapshot(args.snapshot)
        entries = load_entries(snapshot=snapshot)
        spec = snapshot_rubric(snapshot)
        check_snapshot(entries, snapshot, spec)
        if args.command == "check":
            failures = []
            for entry in entries.values():
                try:
                    with entry_context(entry["id"]):
                        check_status(entry)
                except RubricError as exc:
                    failures.append(str(exc))
            if failures:
                for failure in failures:
                    print(failure, file=sys.stderr)
                return 1
            print(f"library check: {len(entries)} entries; {snapshot['id']} verified")
        elif args.command == "catalogue":
            if args.output is None:
                args.output = Path(__file__).resolve().parents[2] / "docs/library"
                if snapshot.get("fixed_dimensions"):
                    args.output /= snapshot["id"]
            pages = catalogue(entries, snapshot, spec)
            if args.write:
                args.output.mkdir(parents=True, exist_ok=True)
                for name, raw in pages.items():
                    (args.output / name).write_bytes(raw)
            else:
                actual = {p.name: p.read_bytes() for p in args.output.glob("*.md")}
                for name in sorted(pages.keys() | actual.keys()):
                    if actual.get(name) != pages.get(name):
                        raise RubricError(f"library_catalogue_mismatch:{name}")
            verb = "written" if args.write else "verified"
            print(f"library catalogue: {len(pages)} pages {verb}")
        else:
            print(json.dumps(export_library(entries, snapshot, spec), ensure_ascii=True, indent=1))
    except (RubricError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
