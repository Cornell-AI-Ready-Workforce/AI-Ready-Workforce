"""Effective scorer facts from a v2 facts sheet (facts-scope F5, F6, F7; L499).

build_effective_facts projects a v2 sheet onto the v1 keys the Study 1 judges read, adds
the scorer-fields overlay of its task and one top-level field per mapped calculation, and
runs validate_facts. A binding pins the written file. The calculation map (calc id to
field name) is an argument with no default. Errors are fixed codes without input text.
"""

import hashlib
import json
import re
from collections.abc import Mapping
from copy import deepcopy

from aiw_scoring.library_selection import trigger_fields
from aiw_scoring.step_prompts_v6 import FIELDS, validate_facts

# The v1 keys (facts-scope I9) in Study 1 sheet order. The calculation fields go where
# headcount and cost_formula stand in a v1 sheet; the overlay fields follow, as the
# overlay setdefault appends them to a Study 1 sheet.
LEADING = (
    "version",
    "task",
    "scenario",
    "open_choices",
    "open_choices_note",
    "things_that_matter",
    "requirements",
    "sources",
)
TRAILING = ("notes",)
# v2 keys the judge never reads: built_from names reviewer-key paths.
DROPPED = ("built_from", "deliverables", "material_gap_items", "minor_points", "calculations")
V2_KEYS = frozenset((*LEADING, *TRAILING, *DROPPED))
FIELD_NAME = re.compile(r"[a-z][a-z0-9_]*")


def _calculation(sheet, calc_id):
    rows = [row for row in sheet["calculations"] if row.get("id") == calc_id]
    if not rows:
        raise ValueError("facts_calculation_unknown")
    if len(rows) > 1:
        raise ValueError("facts_calculation_id_duplicate")
    rule, tolerance = rows[0].get("rule"), rows[0].get("tolerance")
    if any(not isinstance(part, str) or not part.strip() for part in (rule, tolerance)):
        raise ValueError("facts_calculation_text_invalid")
    # The form of agent_flow.facts.build_scorer_facts.
    return rule + " " + tolerance


def build_effective_facts(sheet: Mapping, overlay: Mapping, calculations: Mapping) -> dict:
    """The effective scorer facts of one v2 sheet.

    ``overlay`` is the scorer-fields document keyed by task; ``calculations`` maps a calc
    id of the sheet to the top-level field that holds its rule and tolerance.
    """
    if not isinstance(sheet, Mapping) or set(sheet) != V2_KEYS:
        raise ValueError("facts_v2_keys_invalid")
    fields = overlay.get(str(sheet["task"])) if isinstance(overlay, Mapping) else None
    if not isinstance(fields, Mapping):
        raise ValueError("facts_overlay_task_missing")
    extra = set(fields) - set(FIELDS)
    if not set(FIELDS) <= set(fields) or (extra and extra - trigger_fields()):
        raise ValueError("facts_overlay_fields_invalid")
    gaps, own = [row.get("item_id") for row in sheet["material_gap_items"]], fields["material_gaps"]
    if (
        not isinstance(own, list)
        or any(not isinstance(gap, str) for gap in (*gaps, *own))
        or sorted(own) != sorted(gaps)
    ):
        raise ValueError("facts_material_gaps_mismatch")
    taken = {*V2_KEYS, *fields}
    mapped = {}
    for calc_id, field in calculations.items():
        if not isinstance(field, str) or not FIELD_NAME.fullmatch(field):
            raise ValueError("facts_calculation_field_invalid")
        if field in taken:
            raise ValueError("facts_calculation_field_duplicate")
        taken.add(field)
        mapped[field] = _calculation(sheet, calc_id)
    facts = {key: sheet[key] for key in LEADING}
    facts.update(mapped)
    facts.update({key: sheet[key] for key in TRAILING})
    facts.update(fields)
    facts = deepcopy(facts)
    validate_facts(facts)
    return facts


def facts_file_bytes(facts: Mapping) -> bytes:
    """The bytes of a Study 1 facts sheet file: key order kept, indent 1, final newline."""
    return (json.dumps(facts, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def effective_sha256(facts: Mapping) -> str:
    """The binding effective_sha256 of a written file (its overlay fields are present)."""
    return hashlib.sha256(json.dumps(facts, sort_keys=True).encode()).hexdigest()
