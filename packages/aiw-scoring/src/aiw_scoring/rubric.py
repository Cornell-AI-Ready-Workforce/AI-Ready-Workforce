"""Strict, inert JSON rubric loading. This module does not select or replace a scorer.

Pins hash exact file bytes. A declared hash must equal the digest, except for the old
hashes in pin_hashes.py (L720); the receipt records the declared hash.
The stable ``document`` block is the entire file;
``section:<heading>`` selects a Markdown section, including its heading. Library
block IDs (P1, P2, ...) select the bytes between their existing delimiters.
All paths are repository-relative; load_package_rubric reads them from the installed
package and a caller mapping, with no repository checkout. Shared profiles expand
before validation of references. Sources, items, gates and records can each use a hash-pinned
``$include`` section. Includes cannot nest. Flat documents remain supported.
Compiled mappings, arrays and referenced bytes are immutable.
"""

import hashlib
import json
import math
import re
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path
from types import MappingProxyType
from typing import Any

import fastjsonschema

from aiw_scoring.library_triggers import trigger_on
from aiw_scoring.pin_hashes import pin_hash_matches

SCHEMAS = Path(__file__).parent / "schemas" / "rubrics"
DEFAULT_RUBRIC = SCHEMAS / "study1-draft11.json"
DIMENSIONS = ("description", "delegation", "discernment", "diligence")


class RubricError(ValueError):
    """A malformed or unauthenticated rubric cannot be compiled.

    The message starts with ``code``. ``location`` is an engine-built path (a pinned file,
    a locked field or a must_not_share entry), or None.
    """

    def __init__(self, message, *, location=None):
        super().__init__(message)
        self.code = message.partition(":")[0]
        self.location = location


@dataclass(frozen=True)
class PackageRoot:
    """Pins under src/aiw_research/ resolve in the installed package directory.

    ``outside`` maps every other pin path to its bytes; ``used`` records the keys read.
    """

    outside: Any
    used: set


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RubricError(f"duplicate_key: {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise RubricError(f"invalid_json_constant: {value}")


def _finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        _invalid_constant(value)
    return number


def read_json(raw):
    try:
        return json.loads(
            raw,
            object_pairs_hook=_unique,
            parse_constant=_invalid_constant,
            parse_float=_finite_float,
        )
    except RubricError:
        raise
    except (ValueError, UnicodeError) as exc:
        raise RubricError(f"invalid_json: {exc}") from exc


def _meta_schema(name):
    return files(__package__).joinpath("schemas", "rubrics", name).read_bytes()


def _package_directory():
    directory = files(__package__)
    if not isinstance(directory, Path):
        raise RubricError("package_not_a_directory")
    return directory.resolve()


# Pin namespace (L525). Pins keep their paths from the private research repository.
# A pin under PACKAGE_PIN_PREFIX reads the package directory. A pin under
# RATING_PIN_DIRECTORY reads the package rating/ folder through the default root.
# The default root refuses every other pin.
PACKAGE_PIN_PREFIX = ("src", "aiw_research")
RATING_PIN_DIRECTORY = "rating"


def _package_root():
    """The default root in the scoring package: package pins and rating/ facts sheets."""
    rating = _package_directory() / RATING_PIN_DIRECTORY
    pins = {
        f"{RATING_PIN_DIRECTORY}/{path.name}": path.read_bytes()
        for path in sorted(rating.glob("*.json"))
    }
    return PackageRoot(MappingProxyType(pins), set())


@cache
def _validator(name):
    # One compile for each package schema in a process: a compile costs far more than a validation.
    return fastjsonschema.compile(read_json(_meta_schema(name)), use_default=False)


def _validate(value, name):
    try:
        _validator(name)(value)
    except fastjsonschema.JsonSchemaException as exc:
        raise RubricError(f"schema: {exc.message}") from exc


def _freeze(value):
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(child) for key, child in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(child) for child in value)
    return value


def _safe_name(name):
    path = Path(name)
    forbidden = {"data", "derived", "locked", "packet.md"}
    if (
        path.is_absolute()
        or ".." in path.parts
        or any(
            part.casefold() in forbidden
            or part.casefold().startswith((".env", "panel-"))
            or "answer" in part.casefold()
            for part in path.parts
        )
    ):
        raise RubricError(f"unsafe_reference: {name}")
    return path


def _in_package(path):
    return path.parts[:2] == PACKAGE_PIN_PREFIX


def _safe_path(root, name):
    parts = _safe_name(name).parts
    if isinstance(root, PackageRoot):
        if not _in_package(Path(name)):
            raise RubricError(f"package_reference_required: {name}")
        root, parts = _package_directory(), parts[2:]
    target = root
    for part in parts:
        target = target / part
        if target.is_symlink():
            raise RubricError(f"symlink_reference: {name}")
    if not target.is_file() or not target.resolve().is_relative_to(root):
        raise RubricError(f"unresolved_file: {name}")
    return target


def _block(raw, block):
    if block == "document":
        return raw
    lines = raw.splitlines(keepends=True)
    if block.startswith("section:"):
        heading = block.removeprefix("section:").encode()
        if not re.fullmatch(rb"#{1,6} .+", heading):
            raise RubricError("invalid_section_anchor")
        starts = [i for i, line in enumerate(lines) if line.rstrip(b"\r\n") == heading]
        if len(starts) != 1:
            raise RubricError("unresolved_section_anchor")
        start = starts[0]
        depth = len(heading.split(b" ")[0])
        end = next(
            (
                i
                for i in range(start + 1, len(lines))
                if re.match(rb"#{1," + str(depth).encode() + rb"} ", lines[i])
            ),
            len(lines),
        )
        return b"".join(lines[start:end])
    if re.fullmatch(r"P\d+", block):
        starts = [i for i, line in enumerate(lines) if line.startswith(f"=== {block} ".encode())]
        if len(starts) == 1:
            start = starts[0] + 1
            for end in range(start, len(lines)):
                if lines[end].rstrip(b"\r\n") == b"=== end ===":
                    return b"".join(lines[start:end])
    raise RubricError(f"unresolved_block: {block}")


def _read(root, name):
    if not isinstance(root, PackageRoot) or _in_package(_safe_name(name)):
        return _safe_path(root, name).read_bytes()
    if name not in root.outside:
        raise RubricError(f"outside_pin_missing: {name}")
    raw = root.outside[name]
    if not isinstance(raw, bytes):
        raise RubricError(f"outside_pin_not_bytes: {name}")
    root.used.add(name)
    return raw


def _pin(root, reference, receipts):
    name = reference["file"]
    block = reference["block"]
    declared = reference["sha256"]
    selected = _block(_read(root, name), block)
    digest = hashlib.sha256(selected).hexdigest()
    if not pin_hash_matches(name, declared, digest, block=block):
        raise RubricError(f"reference_hash_mismatch: {name}", location=name.strip())
    receipts[f"{name}#{block}"] = declared
    return selected


def package_pin(reference):
    """Verify and read an installed pin, or return None for a unit-local file."""
    if not _in_package(_safe_name(reference["file"])):
        return None
    return _pin(PackageRoot({}, set()), reference, {})


def _ids(rows, label):
    result = {row["id"]: row for row in rows}
    if len(rows) != len(result):
        raise RubricError(f"duplicate_id: {label}")
    return result


def _require(reference, definitions, label):
    if reference not in definitions:
        raise RubricError(f"unresolved_reference: {label}: {reference}")
    return definitions[reference]


def _check_cycles(sources):
    visited, pending = set(), set()

    def visit(name):
        if name in pending:
            raise RubricError(f"reference_cycle: {name}")
        if name in visited:
            return
        pending.add(name)
        for child in sources[name].get("depends_on", ()):
            _require(child, sources, "source_dependency")
            visit(child)
        pending.remove(name)
        visited.add(name)

    for name in sources:
        visit(name)


def _retired(value, retired):
    if isinstance(value, dict):
        for key, child in value.items():
            _retired(key, retired)
            _retired(child, retired)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _retired(child, retired)
    elif isinstance(value, str):
        if (
            set(re.findall(r"(?<![A-Za-z0-9_])[a-z]+_\d+(?:_\d+)*(?![A-Za-z0-9_])", value))
            & retired
        ):
            raise RubricError("retired_id_in_active_contract")


@dataclass(frozen=True)
class CompiledRubric:
    specification: Any
    policies: Any
    prose: Any
    templates: Any
    tiers: Any
    receipts: Any
    historical_tiers: Any
    sha256: str
    base: Any = None
    binding: Any = None

    @property
    def description_any_time(self) -> bool:
        # The base retains optional items omitted from the unit's selection.
        items = (self.base or self).specification["items"]
        return not any(
            "before_file" in row["filters"] for row in items if row["dimension"] == "description"
        )

    def inventory(self, *, must_not_share=False):
        data = self.specification
        removed = data["calibration"]["removal"]
        retired_goal = {removed["item"]} if removed["removed"] else set()

        def active(row):
            return trigger_on(row.get("activation", "always"), {"must_not_share": must_not_share})

        result = {key: {} for key in ("scored", "substeps", "faults", "records", "sources")}
        for dim in DIMENSIONS:
            items = [i for i in data["items"] if i["dimension"] == dim and active(i)]
            result["scored"][dim] = frozenset(i["id"] for i in items) - retired_goal
            result["substeps"][dim] = frozenset(
                step["id"] for i in items for step in i["reduce"].get("steps", ())
            )
            result["faults"][dim] = frozenset(
                g["id"] for g in data["gates"] if g["dimension"] == dim
            )
            result["records"][dim] = frozenset(
                field
                for row in data["records"]
                if row["dimension"] in (dim, "all") and active(row)
                for field in row["fields"]
            )
            result["sources"][dim] = frozenset(
                name
                for name, row in data["sources"].items()
                if row["dimension"] in (dim, "all") and row["origin"] == "judge" and active(row)
            )
            overlay = data.get("derivation", {})
            result["records"][dim] |= frozenset(
                name
                for row in overlay.get("gap_flags", ())
                if row["dimension"] == dim
                for name in row["suffixes"].values()
            ) | frozenset(
                row["field"] for row in overlay.get("code_flags", ()) if row["dimension"] == dim
            )
        result.update(
            tier_ids=frozenset(data["calibration"]["tier_ids"]),
            declared_tier_ids=frozenset(i["id"] for i in data["items"] if i["kind"] == "binary")
            | frozenset(s for values in result["substeps"].values() for s in values),
            retired_ids=frozenset(data["migrations"]["retired_ids"]),
            goal_removed=removed["removed"],
        )
        return result


def load_rubric(path=DEFAULT_RUBRIC, *, root=None, binding=None, description_contract=True):
    """Authenticate all dependencies and compile without executing rubric rules.

    ``binding`` (a scenario_binding.ScenarioBinding) binds a derivation rubric to one
    scenario; a schema_version 1 rubric refuses it. ``description_contract=False``
    compiles a derivation rubric without its Description contract, for saved answers
    from a prompt that predates it (L523); a rubric without one refuses it.
    """
    return _load(path, root, binding, base=False, description_contract=description_contract)


def load_base(path, root, binding, description_contract=None, *, candidates=None):
    """The base of a derivation rubric; a binding replaces only its facts rows.

    ``description_contract`` (an overlay section) replaces the Description judge
    contract of the base and adds its fault gates (L523)."""
    return _load(path, root, binding, base=True, contract=description_contract,
                 candidates=candidates)


def _load(path, root, binding, *, base, contract=None, description_contract=True, candidates=None):
    if not isinstance(root, PackageRoot):
        root = Path(root).resolve() if root is not None else _package_root()
    return _load_bytes(
        Path(path).read_bytes(),
        root,
        binding,
        base=base,
        contract=contract,
        candidates=candidates,
        description_contract=description_contract,
    )


def _load_bytes(raw, root, binding, *, base, contract=None, description_contract=True,
                candidates=None, dimensions=DIMENSIONS):
    """Compile rubric bytes; ``root`` is a resolved directory or a PackageRoot (unit.py).

    ``dimensions`` is a unit's declared set (unit.compile_unit); a derivation applies it."""
    if len(raw) > 20_000:
        raise RubricError("rubric_file_too_large")
    data = read_json(raw)
    if isinstance(data, dict) and data.get("schema_version") == "2":
        from aiw_scoring.rubric_derivation import compile_derivation

        return compile_derivation(
            data, raw, root, binding, description_contract=description_contract,
            dimensions=dimensions,
        )
    if binding is not None and not base:
        raise RubricError("binding_requires_derivation")
    if not description_contract:
        raise RubricError("description_contract_requires_derivation")
    schema_name = "rubric-candidates.schema.json" if candidates else "rubric.schema.json"
    _validate(data, schema_name)
    receipts = {
        name: hashlib.sha256(_meta_schema(name)).hexdigest()
        for name in (schema_name, "policies.schema.json", "generation.schema.json")
    }
    for field in ("sources", "items", "gates", "records"):
        value = data[field]
        if isinstance(value, dict) and "$include" in value:
            body = _pin(root, value["$include"], receipts)
            if len(body) > 20_000:
                raise RubricError(f"rubric_section_too_large: {field}")
            section = read_json(body)
            if isinstance(section, dict) and "$include" in section:
                raise RubricError(f"nested_section_include: {field}")
            data[field] = section
    if contract is not None:
        from aiw_scoring.rubric_derivation import merge_description_contract

        merge_description_contract(data, contract, root, receipts)
    if candidates is not None:
        from aiw_scoring.rubric_candidates import merge_candidates_contract

        merge_candidates_contract(data, candidates, root, receipts)
    _validate(data, schema_name)
    templates, policies = {}, {}
    template_ids = _ids(data["templates"], "templates")
    for name, template in template_ids.items():
        body = _pin(root, template["pin"], receipts)
        templates[name] = body
        if template["kind"] == "generation":
            _validate(read_json(body), "generation.schema.json")
        if template["kind"] == "policies":
            document = read_json(body)
            _validate(document, "policies.schema.json")
            for section in ("filters", "unknown_policies", "source_profiles", "item_profiles"):
                target = policies.setdefault(section, {})
                if target.keys() & document[section].keys():
                    raise RubricError(f"duplicate_policy: {section}")
                target.update(document[section])
            if "evidence" in policies:
                raise RubricError("duplicate_evidence_policy")
            policies["evidence"] = document["evidence"]
    for section in ("filters", "unknown_policies", "source_profiles", "item_profiles", "evidence"):
        _require(section, policies, "policies")
    for name, source in data["sources"].items():
        profile = _require(source.pop("profile"), policies["source_profiles"], "source_profile")
        data["sources"][name] = {**profile, **source}
    for item in data["items"]:
        profile = _require(item.pop("policy"), policies["item_profiles"], "item_policy")
        item.update({**profile, **item})
    prose = {name: _pin(root, value, receipts) for name, value in data["prose"].items()}
    if binding is not None:
        # load_binding read and checked these pins and the effective facts of each task.
        data["facts_bindings"] = binding.facts_rows()
        receipts.update(binding.receipts)
    for row in data["facts_bindings"] if binding is None else ():
        facts = read_json(_pin(root, row["approved"], receipts))
        overlays = read_json(_pin(root, row["overlay"], receipts))
        if facts.get("task") != row["task"]:
            raise RubricError("facts_task_mismatch")
        for key, value in _require(str(row["task"]), overlays, "facts_overlay").items():
            facts.setdefault(key, value)
        if (
            hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
            != row["effective_sha256"]
        ):
            raise RubricError("effective_facts_hash_mismatch")
        for mapping in row["calculations"]:
            _require(mapping["from_field"], facts, "calculation_field")
    historical_tiers = read_json(_pin(root, data["migrations"]["historical_tiers"], receipts))
    from aiw_scoring.rubric_checks import check_contract

    tiers = read_json(_pin(root, data["calibration"]["final_tiers"], receipts))
    provenance = read_json(_pin(root, data["calibration"]["provenance"], receipts))
    for override in data["calibration"]["overrides"]:
        _pin(root, override["provenance"], receipts)
    check_contract(data, policies, prose, templates, tiers, provenance)
    from aiw_scoring.rubric_contract_checks import check_consumers

    check_consumers(data, policies, templates, historical_tiers, candidates_contract=candidates)
    return CompiledRubric(
        *map(_freeze, (data, policies, prose, templates, tiers, receipts, historical_tiers)),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def load_package_rubric(name, *, outside_pins, binding=None):
    """Load a rubric of the installed package, such as ``study1-draft13.json``.

    Pins under src/aiw_research/ are package resources. ``outside_pins`` maps every other
    pin path (today rating/facts-sheet-v1-task1.json and -task2.json) to its bytes, with
    the same sha256 checks. A missing or unused key is refused. With a ``binding``
    (load_package_binding), the binding supplies the facts rows, so the base rubric facts
    sheets are not read and ``outside_pins`` is usually empty.
    """
    root = PackageRoot(MappingProxyType(dict(outside_pins)), set())
    path = _safe_path(root, f"src/aiw_research/schemas/rubrics/{name}")
    rubric = load_rubric(path, root=root, binding=binding)
    extra = root.outside.keys() - root.used
    if extra:
        paths = ", ".join(sorted(map(str, extra)))
        raise RubricError(f"outside_pin_extra: {paths}", location=paths.strip())
    return rubric
