"""Complete, text-free saved-cell contract.

Only source_run and source_cell_sha256 are excluded from scoring comparison;
the saved-run reader compares them separately as receipts. No scoring field is
excluded. Raw/joined answer objects use canonical JSON UTF-8 hashes. Every
other free-text string uses its exact UTF-8 hash, without normalization.
"""

import json
import re

from aiw_scoring.equivalence_diff import Vocabulary, safe_names, safe_value
from aiw_scoring.hashes import digest

CORE_FIELDS = frozenset(
    "steps_version scorer items item_statuses floor faults leak gates cannot_assess "
    "raw_answer joined_answer record level score earned possible lower_bound reasons".split()
)
RECEIPT_FIELDS = frozenset({"source_run", "source_cell_sha256"})
ANSWER_FIELDS = frozenset({"raw_answer", "joined_answer"})
# yes, medium_or_hard and hard: the L521 lower-bound counts (levels.COUNT_FIELDS).
OPTIONAL_FIELDS = frozenset({"code_facts", "flag", "flags", "yes", "medium_or_hard", "hard"})
TEXT_KEYS = frozenset({"note", "notes", "quote", "text", "body", "content"})
# L523: a contract fault a saved answer from an older prompt cannot hold.
NOT_ASSESSED = "not_assessed"


def reserved_cell_fields(data):
    return (
        CORE_FIELDS
        | OPTIONAL_FIELDS
        | RECEIPT_FIELDS
        | {name + "_sha256" for name in ANSWER_FIELDS}
        | {field for row in data["records"] for field in row["fields"]}
    )


def annotation_fields(spec, dimension):
    overlay = spec.specification.get("derivation", {})
    return {
        **{
            name: "gap"
            for row in overlay.get("gap_flags", ())
            if row["dimension"] == dimension
            for name in row["suffixes"].values()
        },
        **{
            row["field"]: "code"
            for row in overlay.get("code_flags", ())
            if row["dimension"] == dimension
        },
    }


def vocabulary(spec):
    names = safe_names(spec)
    paths = set(names.paths) | reserved_cell_fields(spec.specification)
    for dimension in ("description", "delegation", "discernment", "diligence"):
        paths.update(annotation_fields(spec, dimension))
    return Vocabulary(
        frozenset(paths), names.values | {spec.specification["revision"], NOT_ASSESSED}
    )


def safe_key(key, names):
    return key if key in names.paths or re.fullmatch(r"[a-f0-9]{64}", key) else digest(key.encode())


def protect(value, names, *, text=False):
    if isinstance(value, str):
        allowed, _ = safe_value(value, names)
        return value if allowed and not text else {"sha256": digest(value.encode("utf-8"))}
    if isinstance(value, list):
        return [protect(child, names, text=text) for child in value]
    if isinstance(value, dict):
        return {
            safe_key(key, names): protect(
                child,
                names,
                text=text or key in TEXT_KEYS or key in ("flag", "flags"),
            )
            for key, child in value.items()
        }
    return value


def projection(cell, dimension, spec):
    """Compare every declared field; unknown top-level fields fail closed."""
    flags = annotation_fields(spec, dimension)
    records = {
        name
        for row in spec.specification["records"]
        if row["dimension"] in (dimension, "all")
        for name in row["fields"]
    }
    allowed = CORE_FIELDS | OPTIONAL_FIELDS | RECEIPT_FIELDS | records | flags.keys()
    if cell.keys() - allowed:
        raise ValueError("engine_saved_unclassified_cell_field")
    if not CORE_FIELDS <= cell.keys():
        raise ValueError("engine_saved_missing_cell_field")
    for name, kind in flags.items():
        if kind == "code" and type(cell.get(name)) is not bool:
            raise ValueError("engine_saved_code_flag")
        if kind == "gap" and name not in cell:
            raise ValueError("engine_saved_gap_flag")
        if kind == "gap" and type(cell[name]) is not bool and cell[name] != "cannot_assess":
            raise ValueError("engine_saved_gap_flag")
    names = vocabulary(spec)
    result = {}
    for key, value in cell.items():
        if key in RECEIPT_FIELDS:
            continue
        if key in ANSWER_FIELDS:
            raw = json.dumps(
                value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
            )
            result[key + "_sha256"] = digest(raw.encode("utf-8"))
        else:
            result[key] = protect(value, names, text=key in ("flag", "flags"))
    return result
