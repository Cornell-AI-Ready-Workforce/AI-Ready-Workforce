"""Compile a scoring unit: the files that make one scenario scoreable (L537).

A unit travels in the scenario bundle and freezes in each session snapshot. ``files`` maps
each unit pin path to its text; the engine reads the UTF-8 bytes of that text. ``rubric``
and ``binding`` are pin paths. The pin rule of rubric.py applies to every pin: a path under
src/aiw_research/ reads the installed package (the base rubric, its includes, the judge
prose and the Study 1 tiers), and any other path reads ``files``. A derivation base must be
a package pin (package_reference_required). Every file must be read, so the caller leaves
out the wording file, which is not a pin. compile_unit returns the ResolvedBinding that
resolve_binding returns for a package binding: pass it to score_session and unit_pins.
unit_sha256 is the sha256 of the canonical JSON of the whole unit (plan section 12).

The rubric is one of ENGINE_RUBRICS by its package path, or a derivation that changes
only UNIT_FIELDS, including protected_match and exclude_items. Its candidates contract or base
pin selects the engine. Its derivation items start with that engine's items, unchanged and in order;
new items follow them (L537). exclude_items removes scored items after compilation (L554).
Every other field, including the Description contract and level 5 rule, equals that engine. A unit
file can only be the rubric, the binding, the binding overlay, a binding facts sheet, the
rubric tiers file or a judged item file. compile_unit runs these checks at push and at scoring.

Errors are RubricError. The message is the engine code; some codes end with ": <pin path>"
or a schema message. unit_files_invalid: ``files`` is not a mapping of path text to text
that encodes as UTF-8, or ``rubric`` or ``binding`` is not text. unit_binding_missing: the
binding is not a key of ``files``, so unit_sha256 covers its bytes. unit_pin_role_invalid:
the engine read a unit file in another role. unit_rubric_locked: the rubric changes a
field outside UNIT_FIELDS, or a draft 13 item. Codes that name paths or fields join them
with ", ".
"""

import hashlib
import json
from collections.abc import Collection, Mapping
from types import MappingProxyType

from aiw_scoring.binding_resolution import ResolvedBinding, compute_facts_sha256
from aiw_scoring.candidates_final import SIX_ITEMS
from aiw_scoring.library_judged import unit_roles
from aiw_scoring.library_runtime import CANDIDATE_DRAFTS
from aiw_scoring.rubric import DIMENSIONS, PackageRoot, RubricError, _load_bytes, _read, read_json
from aiw_scoring.scenario_binding import _compile as _compile_binding

ENGINE_RUBRIC = "src/aiw_research/schemas/rubrics/study1-draft13.json"
CANDIDATES_ENGINES = tuple(f"src/aiw_research/schemas/rubrics/study1-draft{draft}.json"
                           for draft in CANDIDATE_DRAFTS.values())
ENGINE_RUBRICS = (ENGINE_RUBRIC, "src/aiw_research/schemas/rubrics/study1-draft13-l630.json",
                  *CANDIDATES_ENGINES)
UNIT_FIELDS = frozenset({"items", "tiers", "scenario_id", "revision", "owner_locks",
                         "protected_match", "exclude_items", "library"})


def _unit_bytes(files, rubric, binding) -> dict[str, bytes]:
    if (
        not isinstance(files, Mapping)
        or not isinstance(rubric, str)
        or not isinstance(binding, str)
        or not all(isinstance(key, str) and isinstance(text, str) for key, text in files.items())
    ):
        raise RubricError("unit_files_invalid")
    try:
        return {path: text.encode("utf-8") for path, text in files.items()}
    except UnicodeEncodeError:
        raise RubricError("unit_files_invalid") from None


def unit_sha256(unit: Mapping[str, object]) -> str:
    """sha256 of the UTF-8 canonical JSON of a unit {version_label, rubric, binding, tiers?,
    wording?, files}: keys sorted, separators "," and ":", non-ASCII text kept as is. A
    tiers or wording of None is left out, as ScoringUnit.model_dump leaves it out."""
    kept = {
        key: value
        for key, value in unit.items()
        if not (key in ("tiers", "wording") and value is None)
    }
    raw = json.dumps(kept, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _declared(dimensions: Collection[str] | None) -> frozenset[str]:
    if dimensions is None:
        return frozenset(DIMENSIONS)
    names = list(dimensions)
    if not names or len(names) != len(set(names)) or not set(names) <= set(DIMENSIONS):
        raise RubricError("unit_dimensions_invalid")
    return frozenset(names)


def compile_unit(files: Mapping[str, str], rubric: str, binding: str,
                 dimensions: Collection[str] | None = None) -> ResolvedBinding:
    """Compile the unit binding and its derivation rubric bound to it (module docstring).

    The binding id and the scenario id are the binding scenario_id. binding_sha256 is the
    sha256 of the binding bytes and facts_sha256 follows compute_facts_sha256.

    ``dimensions`` is the unit's declared dimension set (L760); None is all four. The
    rules that require items or gates (the item minimum, the level floor, the required
    gates and the Discernment set) hold only for the declared dimensions. An empty,
    repeated or unknown name raises unit_dimensions_invalid.
    """
    declared = _declared(dimensions)
    root = PackageRoot(MappingProxyType(_unit_bytes(files, rubric, binding)), set())
    if binding not in root.outside:
        raise RubricError(f"unit_binding_missing: {binding}")
    try:
        bound = _compile_binding(_read(root, binding), root)
        compiled = _load_bytes(_read(root, rubric), root, bound, base=False,
                               dimensions=declared)
    except RubricError:
        raise
    except ValueError as exc:
        # The tiers check of a derivation raises a plain ValueError with its engine code.
        raise RubricError(str(exc)) from exc
    from aiw_scoring.library_selection import check_unit_library

    check_unit_library(compiled)
    sheets = {
        row["task"]: _read(root, row["approved"]["file"]) for row in bound.specification["facts"]
    }
    data = read_json(_read(root, rubric))
    engines = [read_json(_read(root, path)) for path in ENGINE_RUBRICS]
    contract = data.get("candidates_contract")
    if contract:
        engine = next((candidate for candidate in engines
                       if candidate.get("candidates_contract") == contract), None)
        if engine is None:
            raise RubricError("unit_rubric_locked: candidates_contract",
                              location="candidates_contract")
    else:
        engine = next(
            (candidate for candidate in engines if not candidate.get("candidates_contract")
             and candidate["base"] == data.get("base")),
            engines[0],
        )
    roles = {rubric, binding, bound.specification["overlay"]["file"], data["tiers"]["file"]}
    roles.update(row["approved"]["file"] for row in bound.specification["facts"])
    roles.update(unit_roles(data))
    if root.used - roles:
        raise RubricError(f"unit_pin_role_invalid: {', '.join(sorted(root.used - roles))}")
    locked = sorted(
        key
        for key in (data.keys() | engine.keys()) - UNIT_FIELDS
        if data.get(key) != engine.get(key)
    )
    # L537: a unit adds items after the draft 13 items; it cannot drop, change or move one.
    if data["items"][: len(engine["items"])] != engine["items"]:
        locked = sorted([*locked, "items"])
    # L630 names the additive engine; it cannot label an unchanged draft 13 base.
    if "L630" in data.get("owner_locks", []) and "L630" not in engine["owner_locks"]:
        locked = sorted([*locked, "owner_locks"])
    if (set(data.get("owner_locks", [])) & {f"L{number}" for number in range(664, 672)}
            and not contract):
        locked = sorted(set(locked) | {"owner_locks"})
    if locked:
        raise RubricError(f"unit_rubric_locked: {', '.join(locked)}", location=", ".join(locked))
    if (contract and "discernment" in declared
            and set(compiled.inventory()["scored"]["discernment"]) != SIX_ITEMS):
        raise RubricError("unit_discernment_set_locked")
    extra = root.outside.keys() - root.used
    if extra:
        paths = ", ".join(sorted(extra))
        raise RubricError(f"outside_pin_extra: {paths}", location=paths.strip())
    scenario_id = bound.specification["scenario_id"]
    return ResolvedBinding(
        binding_id=scenario_id,
        scenario_id=scenario_id,
        binding_sha256=bound.sha256,
        facts_sha256=compute_facts_sha256(sheets),
        binding=bound,
        rubric=compiled,
        facts=MappingProxyType({task: read_json(raw) for task, raw in sheets.items()}),
    )
