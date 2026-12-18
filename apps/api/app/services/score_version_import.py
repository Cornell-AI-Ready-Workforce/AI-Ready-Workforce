"""Import lab score versions as steps_v1 rows that are never served (L526, L527).

One chunk is one transaction. A session that is refused or conflicts refuses the whole chunk,
and nothing is written. A dry run returns the same outcomes and writes nothing. The import
makes no model call. The caller scopes the tenant from the operator target organization.
"""

from __future__ import annotations

from collections import Counter
from typing import Any
from uuid import UUID

from aiw_scoring.engine_api import BindingResolutionError, entry_sha256, version_pins
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import and_, select

from app.db.router import get_session_for_tenant
from app.models.assessments import AssessmentParticipantModel
from app.models.entities import ScoreResultModel, ScoreRunModel
from app.models.sessions import SessionModel
from app.schemas.instrument_integrity import InstrumentSnapshotError
from app.schemas.score_protocols import StepsSessionRecord
from app.schemas.score_versions import (
    ScoreVersionBundle,
    ScoreVersionCounts,
    ScoreVersionImportResponse,
    ScoreVersionOutcome,
    ScoreVersionOutcomeName,
)
from app.services.score_run import record_score_version
from app.services.recovery_day_v3 import recovery_day_v3_pins
from app.services.steps_binding import session_version_label, unit_dimensions

FORMAT = "aiw-score-versions/1"
VERSION_LABEL = "recovery_day_v1"
VERSION_PINS = {VERSION_LABEL: version_pins, "recovery_day_v3": recovery_day_v3_pins}
SOURCE = "lab_import"
# The stored protocol of a Study 1 served run. Every Study 1 served run holds this value, and L539 leaves
# them stored; the retired predicate cannot tell them from other retired rows, so the import names the value.
STUDY1_SERVED_PROTOCOL = "moves_v1"
ENTRY_KEYS = frozenset(
    ("session_id", "task", "order_rule", "dimension_order", "packet_sha256", "entry_sha256", "dimensions")
)
# The row holds session_id and task. ref and note are free text, so the record leaves them out.
ROW_KEYS = ("session_id", "task")
FREE_TEXT_KEYS = ("ref", "note")
# StepsSessionRecord codes that an entry keeps; any other entry failure is score_version_entry_invalid.
RECORD_CODES = ("steps_record_dimensions_invalid", "steps_record_counts_invalid")
# Each bundle pin must equal version_pins() of the installed package; the code names the pin.
PIN_CODES = {
    "rubric_sha256": "score_version_rubric_pin_mismatch",
    "prompt_sha256": "score_version_prompt_pin_mismatch",
    "levels_table_sha256": "score_version_levels_table_pin_mismatch",
    "binding_sha256": "score_version_binding_pin_mismatch",
    "tier_source_sha256": "score_version_tier_source_pin_mismatch",
    "facts_sha256": "score_version_facts_pin_mismatch",
}


def _refuse(status: int, code: str, detail: str, **extra: Any) -> HTTPException:
    return HTTPException(status, {"error_code": code, "detail": detail, **extra})


def _check_bundle(bundle: ScoreVersionBundle) -> list[str]:
    """Refuse the chunk on a bundle-level failure; return the session ids in order."""
    if bundle.format != FORMAT:
        raise _refuse(422, "score_version_format_unknown", f"format must be {FORMAT}.")
    if bundle.version_label not in VERSION_PINS:
        raise _refuse(422, "score_version_label_unknown", "Unknown score version label.")
    if bundle.source != SOURCE:
        raise _refuse(422, "score_version_source_unknown", f"source must be {SOURCE}.")
    deployed = VERSION_PINS[bundle.version_label]()
    for pin, code in PIN_CODES.items():
        if getattr(bundle.pins, pin) != deployed[pin]:
            raise _refuse(422, code, f"pins.{pin} is not the deployed {bundle.version_label} value.")
    ids = []
    for entry in bundle.sessions:
        raw = entry.get("session_id")
        try:
            canonical = str(UUID(raw)) if isinstance(raw, str) else None
        except ValueError:
            canonical = None
        if canonical is None or canonical != raw:
            raise _refuse(422, "score_version_session_id_invalid", "Each session_id must be a lowercase UUID.")
        ids.append(canonical)
    if len(set(ids)) != len(ids):
        raise _refuse(422, "score_version_session_duplicate", "A session_id appears more than once in the chunk.")
    return ids


def _without_free_text(dimension: Any) -> Any:
    rows = dimension.get("cannot_assess") if isinstance(dimension, dict) else None
    if not isinstance(rows, list):
        return dimension
    kept = [
        {key: value for key, value in row.items() if key not in FREE_TEXT_KEYS} if isinstance(row, dict) else row
        for row in rows
    ]
    return {**dimension, "cannot_assess": kept}


def _entry_record(entry: dict[str, Any], bundle: ScoreVersionBundle) -> StepsSessionRecord | str:
    """The record to store for one entry, or the code that refuses it."""
    task = entry.get("task")
    if not set(entry) <= ENTRY_KEYS or type(task) is not int or task < 1:
        return "score_version_entry_invalid"
    body = {key: value for key, value in entry.items() if key not in ROW_KEYS}
    if isinstance(body.get("dimensions"), dict):
        body["dimensions"] = {name: _without_free_text(value) for name, value in body["dimensions"].items()}
    try:
        record = StepsSessionRecord.model_validate(
            {**body, "version_label": bundle.version_label, "pins": bundle.pins, "lab_run_id": bundle.lab_run_id}
        )
    except ValidationError as exc:
        codes = {next((code for code in RECORD_CODES if code in error["msg"]), None) for error in exc.errors()}
        code = codes.pop() if len(codes) == 1 else None
        return code or "score_version_entry_invalid"
    try:
        computed = entry_sha256(entry)
    except ValueError:
        # A non-finite number (NaN, 1e400) has no canonical JSON form, even in a stripped field.
        return "score_version_entry_invalid"
    if computed != record.entry_sha256:
        return "score_version_entry_sha256_mismatch"
    return record


def _scenario_code(instrument_snapshot: dict[str, Any]) -> str | None:
    """Return a lab-import refusal code for the session, or None for Study 1 (L537).

    Use the frozen unit's version label. A snapshot without a unit uses the
    package label, recovery_day_v1. Return None for that label. Return snapshot
    and label validation errors as codes, or score_version_scenario_unsupported
    for a different valid label.
    """
    try:
        label = session_version_label(instrument_snapshot)
    except (InstrumentSnapshotError, BindingResolutionError) as exc:
        return str(exc)
    return None if label == VERSION_LABEL else "score_version_scenario_unsupported"


def _outcome(
    entry: dict[str, Any],
    record: StepsSessionRecord | str,
    *,
    session: SessionModel | None,
    participant: AssessmentParticipantModel | None,
    served: tuple[ScoreRunModel, ScoreResultModel] | None,
    stored: set[str],
    family_ids: set[str],
) -> tuple[ScoreVersionOutcomeName, str | None]:
    if isinstance(record, str):
        return "refused", record
    if session is None:
        return "refused", "score_version_session_not_found"
    if session.is_preview or (participant is not None and participant.is_preview):
        return "refused", "score_version_session_preview"
    if session.task_family_id not in family_ids:
        return "refused", "score_version_family_not_allowed"
    scenario_code = _scenario_code(session.instrument_snapshot)
    if scenario_code is not None:
        return "refused", scenario_code
    # A record may hold a unit's subset (L760); the entry must hold the dimensions of the session's own unit.
    if set(record.dimensions) != unit_dimensions(session.instrument_snapshot):
        return "refused", "steps_record_dimensions_invalid"
    if participant is None or participant.attempt_index != entry["task"]:
        return "refused", "score_version_task_mismatch"
    # A Study 1 session keeps its stored served run; the version copies its lineage. A session served by
    # steps_v1 already holds its recovery_day_v1 row.
    if served is None or served[1].scoring_protocol != STUDY1_SERVED_PROTOCOL:
        return "refused", "score_version_served_run_missing"
    if not stored:
        return "new", None
    if stored == {record.entry_sha256}:
        return "unchanged", None
    return "conflict", "score_version_conflict"


def import_versions(*, tenant_id: str, bundle: ScoreVersionBundle, dry_run: bool) -> ScoreVersionImportResponse:
    """Check every session of one chunk; write the new versions unless dry_run.

    Writes run under the session row locks, taken in session id order. A session already
    holding a version with this label and the same entry_sha256 is "unchanged"; another
    entry_sha256 is "score_version_conflict". A stored version is never overwritten.
    """
    ids = _check_bundle(bundle)
    records = [_entry_record(entry, bundle) for entry in bundle.sessions]
    with get_session_for_tenant(tenant_id) as db:
        query = (
            select(SessionModel)
            .where(SessionModel.tenant_id == tenant_id, SessionModel.id.in_(ids))
            .order_by(SessionModel.id)
        )
        sessions = {row.id: row for row in db.scalars(query if dry_run else query.with_for_update())}
        participants = {
            row.session_id: row
            for row in db.scalars(
                select(AssessmentParticipantModel).where(
                    AssessmentParticipantModel.organization_id == tenant_id,
                    AssessmentParticipantModel.session_id.in_(ids),
                )
            )
        }
        served = {
            run.session_id: (run, result)
            for run, result in db.execute(
                select(ScoreRunModel, ScoreResultModel)
                .join(
                    ScoreResultModel,
                    and_(
                        ScoreResultModel.tenant_id == ScoreRunModel.tenant_id,
                        ScoreResultModel.score_run_id == ScoreRunModel.id,
                    ),
                )
                .where(
                    ScoreRunModel.tenant_id == tenant_id,
                    ScoreRunModel.session_id.in_(ids),
                    ScoreRunModel.is_current.is_(True),
                    ScoreRunModel.status == "completed",
                )
            )
        }
        stored: dict[str, set[str]] = {}
        for session_id, stored_record in db.execute(
            select(ScoreResultModel.session_id, ScoreResultModel.session_record).where(
                ScoreResultModel.tenant_id == tenant_id,
                ScoreResultModel.session_id.in_(ids),
                ScoreResultModel.scoring_protocol == "steps_v1",
            )
        ):
            if isinstance(stored_record, dict) and stored_record.get("version_label") == bundle.version_label:
                stored.setdefault(session_id, set()).add(stored_record["entry_sha256"])
        family_ids = set(bundle.family_ids)
        outcomes = [
            _outcome(
                entry,
                record,
                session=sessions.get(session_id),
                participant=participants.get(session_id),
                served=served.get(session_id),
                stored=stored.get(session_id, set()),
                family_ids=family_ids,
            )
            for session_id, entry, record in zip(ids, bundle.sessions, records, strict=True)
        ]
        counts = Counter(outcome for outcome, _ in outcomes)
        response = ScoreVersionImportResponse(
            dry_run=dry_run,
            version_label=bundle.version_label,
            lab_run_id=bundle.lab_run_id,
            counts=ScoreVersionCounts(
                new=counts["new"], unchanged=counts["unchanged"], conflict=counts["conflict"], refused=counts["refused"]
            ),
            sessions=[
                ScoreVersionOutcome(session_id=session_id, outcome=outcome, code=code)
                for session_id, (outcome, code) in zip(ids, outcomes, strict=True)
            ],
        )
        if dry_run:
            return response
        if counts["conflict"] or counts["refused"]:
            db.rollback()
            raise _refuse(
                409,
                "score_version_import_refused",
                "A session in the chunk is refused or conflicts; nothing was written.",
                **response.model_dump(mode="json"),
            )
        for session_id, record, (outcome, _) in zip(ids, records, outcomes, strict=True):
            if outcome != "new":
                continue
            assert isinstance(record, StepsSessionRecord)
            run, result = served[session_id]
            record_score_version(
                db,
                tenant_id=tenant_id,
                session_id=session_id,
                record=record,
                rubric_record_id=run.rubric_record_id,
                rubric_owner_tenant_id=run.rubric_owner_tenant_id,
                assessment_template_id=run.assessment_template_id,
                task_family_version=result.task_family_version,
                created_at=run.created_at if bundle.version_label == "recovery_day_v3" else None,
                scored_at=result.scored_at if bundle.version_label == "recovery_day_v3" else None,
            )
        db.commit()
    return response
