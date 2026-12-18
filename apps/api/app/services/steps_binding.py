"""The scoring binding of a steps_v1 session, resolved from its frozen instrument snapshot.

flow_config.scoring_binding names the binding: {"id", "binding_sha256", "facts_sha256"}. A
snapshot with a scoring_unit (L536) scores on its unit: compile_unit builds the binding, its
rubric and its facts sheets from the unit files, and the reference must name that binding. A
snapshot without a unit scores on the package registry, which ships the binding, its rubric
and its facts sheets and refuses a reference whose pins do not match the shipped bytes. A unit
never falls back to the package. The snapshot is the session's copy of the family at launch,
so a later family change does not reach the session.
"""

import json
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import replace
from functools import cache, lru_cache
from threading import Lock
from types import MappingProxyType
from typing import Any

from aiw_scoring.engine_api import (
    BindingResolutionError,
    ResolvedBinding,
    RubricError,
    compile_unit,
    recovery_day_v2_pins,
    resolve_binding,
    version_pins,
)
from pydantic import TypeAdapter, ValidationError

from app.schemas.instrument_integrity import InstrumentSnapshotError, snapshot_scoring_unit
from app.schemas.score_protocols import STEPS_DIMENSIONS, StepsDimension, StepsVersionLabel
from app.schemas.scoring_units import ScoringUnit

from app.services.assessment_bonus import STEPS_KEYS
from app.services.recovery_day_v3 import recovery_day_v3_pins

# The label of a session without a unit; it names the Recovery Day pins (version_pins).
RECOVERY_DAY_LABEL = "recovery_day_v1"
RECOVERY_DAY_PINS: dict[str, Callable[[], dict[str, str]]] = {
    RECOVERY_DAY_LABEL: cache(version_pins),
    "recovery_day_v2": recovery_day_v2_pins,
    "recovery_day_v3": recovery_day_v3_pins,
}
_REFERENCE_KEYS = ("id", "binding_sha256", "facts_sha256")
_LABEL = TypeAdapter(StepsVersionLabel)
# Compiled units by unit_sha256, oldest first. A refusal is not cached.
_UNITS: dict[str, ResolvedBinding] = {}
_UNITS_KEPT = 32
_UNITS_LOCK = Lock()


def _reference(instrument_snapshot: Mapping[str, Any]) -> tuple[str, str, str]:
    flow_config = instrument_snapshot.get("flow_config")
    reference = flow_config.get("scoring_binding") if isinstance(flow_config, Mapping) else None
    if not isinstance(reference, Mapping) or not all(isinstance(reference.get(key), str) for key in _REFERENCE_KEYS):
        raise BindingResolutionError("scoring_binding_missing")
    return reference["id"], reference["binding_sha256"], reference["facts_sha256"]


def _compiled(unit: ScoringUnit, sha256: str) -> ResolvedBinding:
    resolved = _UNITS.get(sha256)
    if resolved is None:
        # The wording file is not a pin, and compile_unit refuses a file it does not read.
        files = {path: text for path, text in unit.files.items() if path != unit.wording}
        try:
            resolved = compile_unit(files, unit.rubric, unit.binding, unit.dimensions)
        except RubricError as error:
            raise BindingResolutionError(f"scoring_unit_invalid:{str(error).partition(':')[0]}") from None
        with _UNITS_LOCK:
            _UNITS[sha256] = resolved
            if len(_UNITS) > _UNITS_KEPT:
                del _UNITS[next(iter(_UNITS))]
    # Every session of the unit, in any tenant, reads the cached entry; each caller gets its own facts sheets.
    return replace(resolved, facts=MappingProxyType({task: deepcopy(sheet) for task, sheet in resolved.facts.items()}))


def resolve_session_binding(instrument_snapshot: dict[str, Any]) -> ResolvedBinding:
    """Resolve the snapshot's binding; refuse a missing reference with scoring_binding_missing.

    The snapshot is the whole session envelope; a partial one raises session_instrument_snapshot_malformed
    (snapshot_scoring_unit).
    A unit session raises the session_instrument_snapshot codes of a malformed or altered unit,
    scoring_unit_invalid:<engine code> for a unit that
    compile_unit refuses, and scoring_binding_reference_mismatch when the reference does not
    name the compiled binding. A session without a unit raises the package codes
    scoring_binding_unknown, scoring_binding_sha256_mismatch and
    scoring_binding_facts_sha256_mismatch. Pass facts[task], rubric and scenario_id of the
    result to score_session.
    """
    reference = _reference(instrument_snapshot)
    unit = snapshot_scoring_unit(instrument_snapshot)
    if unit is None:
        binding_id, binding_sha256, facts_sha256 = reference
        return resolve_binding(binding_id, binding_sha256=binding_sha256, facts_sha256=facts_sha256)
    resolved = _compiled(*unit)
    if reference != (resolved.binding_id, resolved.binding_sha256, resolved.facts_sha256):
        raise BindingResolutionError("scoring_binding_reference_mismatch")
    return resolved


def session_version_label(instrument_snapshot: dict[str, Any]) -> str:
    """The label of the session's scores (L537): its unit's version_label, else recovery_day_v1.

    Raises the session_instrument_snapshot codes, and scoring_version_label_invalid for a label that is not
    <scenario>_v<N> of 32 characters at most.
    """
    unit = snapshot_scoring_unit(instrument_snapshot)
    if unit is None:
        return RECOVERY_DAY_LABEL
    try:
        return _LABEL.validate_python(unit[0].version_label)
    except ValidationError:
        raise BindingResolutionError("scoring_version_label_invalid") from None


def unit_wording(instrument_snapshot: dict[str, Any]) -> Any:
    """The decoded wording file of the snapshot's unit, for steps_wording (L537).

    None when the session has no unit or its unit has no wording file. A wording file that is
    missing from the unit files or is not JSON refuses with steps_wording_invalid; steps_wording
    checks the rows.
    """
    unit = snapshot_scoring_unit(instrument_snapshot)
    if unit is None or unit[0].wording is None:
        return None
    try:
        return json.loads(unit[0].files[unit[0].wording])
    except (KeyError, ValueError):
        raise ValueError("steps_wording_invalid") from None


def session_read_dimensions(instrument_snapshot: Mapping[str, Any]) -> list[StepsDimension] | None:
    """Read only the stored dimension names for display. Scoring verifies the full unit."""
    if "scoring_unit" not in instrument_snapshot:
        return None
    unit = instrument_snapshot["scoring_unit"]
    if not isinstance(unit, Mapping):
        raise InstrumentSnapshotError("session_instrument_snapshot_malformed:scoring_unit")
    if "dimensions" not in unit:
        return list(STEPS_KEYS)
    declared = unit["dimensions"]
    if not isinstance(declared, list) or any(
        not isinstance(name, str) or name not in STEPS_DIMENSIONS for name in declared
    ):
        raise InstrumentSnapshotError("session_instrument_snapshot_malformed:scoring_unit")
    return [key for key in STEPS_KEYS if key in declared]


def unit_dimensions(instrument_snapshot: dict[str, Any]) -> frozenset[str]:
    """The steps dimensions the session scores (L760): its unit's dimensions, else all 4.

    A session without a unit, or with a unit that names no dimensions, scores the 4. Raises the
    session_instrument_snapshot codes of a malformed or altered unit.
    """
    unit = snapshot_scoring_unit(instrument_snapshot)
    declared = unit[0].dimensions if unit is not None else None
    return STEPS_DIMENSIONS if declared is None else frozenset(declared)


@lru_cache(maxsize=32)
def _binding_tasks(binding_id: str, binding_sha256: str, facts_sha256: str) -> frozenset[int]:
    return frozenset(resolve_binding(binding_id, binding_sha256=binding_sha256, facts_sha256=facts_sha256).facts)


def binding_tasks(instrument_snapshot: dict[str, Any]) -> frozenset[int]:
    """The tasks with a facts sheet in the snapshot's binding.

    A unit session reads its compiled unit (cached by unit_sha256). A package binding is cached
    by the 3 pins. A refusal is not cached, so a reference whose pins no longer match raises its
    resolve_session_binding code on every read.
    """
    if "scoring_unit" in instrument_snapshot:
        return frozenset(resolve_session_binding(instrument_snapshot).facts)
    return _binding_tasks(*_reference(instrument_snapshot))

