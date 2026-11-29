"""Snapshot envelope and frozen-case validation shared by writes and migrations."""
from typing import Any

from aiw_scoring.engine_api import unit_sha256
from pydantic import ValidationError

from app.schemas.cases import CaseSpec
from app.schemas.scoring_units import ScoringUnit


class InstrumentSnapshotError(ValueError):
    """The session instrument could not be resolved completely."""


def require_instrument_snapshot(snapshot: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(snapshot, dict) or not snapshot:
        raise InstrumentSnapshotError("session_instrument_snapshot_missing")
    required = {
        "snapshot_version", "task_family", "variant", "task_prompt", "pack", "rubric",
        "flow_config", "attempt", "simulation_spec", "session_scoring_policy",
    }
    missing = sorted(required - snapshot.keys())
    if missing:
        raise InstrumentSnapshotError("session_instrument_snapshot_malformed:" + ",".join(missing))
    return snapshot


def snapshot_scoring_unit(snapshot: dict[str, Any] | None) -> tuple[ScoringUnit, str] | None:
    """Return the frozen scoring unit and its unit_sha256, or None when the session froze no unit."""
    instrument = require_instrument_snapshot(snapshot)
    if "scoring_unit" not in instrument:
        return None
    frozen = instrument["scoring_unit"]
    if not isinstance(frozen, dict) or not isinstance(frozen.get("unit_sha256"), str):
        raise InstrumentSnapshotError("session_instrument_snapshot_malformed:scoring_unit")
    stored = {key: value for key, value in frozen.items() if key != "unit_sha256"}
    try:
        unit = ScoringUnit.model_validate(stored)
    except ValidationError as exc:
        raise InstrumentSnapshotError("session_instrument_snapshot_malformed:scoring_unit") from exc
    if unit_sha256(stored) != frozen["unit_sha256"]:
        raise InstrumentSnapshotError("session_instrument_snapshot_integrity_mismatch:scoring_unit")
    return unit, frozen["unit_sha256"]


def validated_snapshot_case(snapshot: dict[str, Any] | None, *, tenant_id: str) -> CaseSpec:
    frozen_case = require_instrument_snapshot(snapshot).get("case")
    if not isinstance(frozen_case, dict) or "id" not in frozen_case:
        raise InstrumentSnapshotError("session_instrument_snapshot_malformed:case")
    try:
        case = CaseSpec.model_validate(frozen_case)
    except ValueError as exc:
        raise InstrumentSnapshotError("session_instrument_snapshot_malformed:case") from exc
    # Match the authoring table's title bound before storing the projection; PostgreSQL text holds no NUL.
    if len(case.title) > 255 or "\x00" in case.title:
        raise InstrumentSnapshotError("session_instrument_snapshot_malformed:case")
    if case.tenant_id != tenant_id:
        raise InstrumentSnapshotError("session_instrument_snapshot_tenant_mismatch:case")
    # The former SQL probe required the literal key, even when the schema's
    # organization_id alias supplied a valid case tenant.
    if frozen_case.get("tenant_id") != tenant_id:
        raise InstrumentSnapshotError("session_instrument_snapshot_integrity_mismatch:case")
    return case
