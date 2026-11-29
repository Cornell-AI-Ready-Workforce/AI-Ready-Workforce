from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from app.schemas.contracts import EvidencePacket, EvidencePacketContinuityIds, SubmissionReviewRecord
from app.projections import load_stream_slice, stream_position_for
from app.services.calibration_records import get_calibration_record_for_session
from app.services.export_serialization import without_confidence_fields
from app.services.instrument_snapshot import (
    InstrumentSnapshotError,
    require_instrument_snapshot,
)
from app.repositories.runtime import scoring_repository, session_repository
from app.repositories.store import store
from app.schemas.score_protocols import ScoringProtocolRetiredError
from app.services.retired_copies import packet_protocol

EVIDENCE_PACKET_SCHEMA_VERSION = "1.0.0"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _review_for_session(session_id: UUID, tenant_id: str) -> SubmissionReviewRecord | None:
    reviews = [
        SubmissionReviewRecord.model_validate(payload)
        for payload in store.submission_reviews.values_where(tenant_id=tenant_id, session_id=str(session_id))
        if payload.get("tenant_id") == tenant_id and str(payload.get("session_id")) == str(session_id)
    ]
    return sorted(reviews, key=lambda item: item.created_at)[0] if reviews else None


def _job_id_for(job_type: str, target_id: UUID, tenant_id: str) -> UUID | None:
    matches = [
        payload
        for payload in store.job_runs.values_where(
            tenant_id=tenant_id, target_type="session", target_id=str(target_id), job_type=job_type, status="completed",
        )
        if payload.get("tenant_id") == tenant_id
        and payload.get("job_type") == job_type
        and str(payload.get("target_id")) == str(target_id)
        and payload.get("status") == "completed"
    ]
    if not matches:
        return None
    latest = sorted(matches, key=lambda item: str(item.get("completed_at") or item.get("updated_at") or ""))[-1]
    return UUID(str(latest["id"]))


def _audit_log_ids(tenant_id: str, resource_ids: set[str]) -> list[str]:
    rows: list[dict] = []
    for resource_id in sorted(resource_ids):
        rows.extend(store.audit_logs.values_where(tenant_id=tenant_id, resource_id=resource_id))
    rows.sort(key=lambda row: (row["created_at"], row["id"]))
    return [str(row["id"]) for row in rows]


def _snapshot_mapping(
    instrument: dict,
    key: str,
) -> dict:
    payload = instrument.get(key)
    if not isinstance(payload, dict):
        raise InstrumentSnapshotError(
            f"session_instrument_snapshot_malformed:{key}"
        )
    return payload


def build_evidence_packet(session_id: UUID, tenant_id: str) -> EvidencePacket:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != tenant_id:
        raise RuntimeError("session_not_found")
    instrument = require_instrument_snapshot(session.instrument_snapshot)
    task_family = _snapshot_mapping(instrument, "task_family")
    case = _snapshot_mapping(instrument, "case")
    rubric = _snapshot_mapping(instrument, "rubric")
    pack = _snapshot_mapping(instrument, "pack")
    generation = instrument.get("generation_diagnostics")
    if not isinstance(generation, dict):
        raise InstrumentSnapshotError(
            "session_instrument_snapshot_malformed:generation_diagnostics"
        )
    report = scoring_repository.get_report(session_id)
    if report is None:
        raise ValueError("scored report required before evidence packet export")
    review = _review_for_session(session_id, tenant_id)
    if review is None:
        raise ValueError("submitted review required before evidence packet export")
    calibration = get_calibration_record_for_session(session_id, tenant_id=tenant_id)
    if calibration is None:
        raise ValueError("calibration record required before evidence packet export")

    raw_source_pack_id = pack.get("id")
    source_pack_id = (
        UUID(str(raw_source_pack_id))
        if raw_source_pack_id is not None
        else None
    )
    if source_pack_id is not None:
        if pack.get("tenant_id") != tenant_id:
            raise ValueError("source pack required before evidence packet export")
        if pack.get("status") != "approved":
            raise ValueError("approved source pack required before evidence packet export")
        if pack.get("retention_ttl_days") is None:
            raise ValueError("source pack retention policy required before evidence packet export")
    elif case.get("assessment_format") == "facilitator_feedback":
        raise ValueError("approved source pack required before evidence packet export")

    packet_id = uuid4()
    generation_job_id = None
    raw_generation_job_id = generation.get("generation_job_id")
    if raw_generation_job_id:
        generation_job_id = UUID(str(raw_generation_job_id))
    score_job_id = _job_id_for("score", session_id, tenant_id)
    case_id = UUID(str(case["id"]))
    task_family_id = UUID(str(task_family["id"]))
    resource_ids = {str(case_id), str(task_family_id), str(session_id), str(review.id)}
    if source_pack_id is not None:
        resource_ids.add(str(source_pack_id))

    continuity = EvidencePacketContinuityIds(
        source_pack_id=source_pack_id,
        generation_job_id=generation_job_id,
        case_id=case_id,
        task_family_id=task_family_id,
        session_id=session.id,
        submission_id=session.id,
        scoring_job_id=score_job_id,
        score_result_id=report.score_result.id,
        review_id=review.id,
        calibration_snapshot_id=str(calibration.get("cohort_id", "default")),
        export_id=packet_id,
        audit_log_ids=_audit_log_ids(tenant_id, resource_ids),
    )
    source_pack_permissions = pack.get("permissions")
    if not isinstance(source_pack_permissions, dict):
        source_pack_permissions = {}
    stream = load_stream_slice(session_id, tenant_id=tenant_id)
    stream_position = stream_position_for(stream)
    governance = {
        "source_pack_status": pack.get("status") if source_pack_id is not None else None,
        "source_policy_status": "approved" if source_pack_id is not None and pack.get("status") == "approved" else None,
        "source_pack_owner": source_pack_permissions.get("source_pack_owner") or source_pack_permissions.get("approved_by"),
        "source_pack_version": source_pack_permissions.get("source_pack_version"),
        "allowed_ai_policy": source_pack_permissions.get("allowed_ai_policy"),
        "prohibited_assumptions": source_pack_permissions.get("prohibited_assumptions", []),
        "known_failure_cases": source_pack_permissions.get("known_failure_cases", []),
        "retention_ttl_days": pack.get("retention_ttl_days") if source_pack_id is not None else session.policy.get("retention_ttl_days"),
        "reviewer_note_visibility": pack.get("reviewer_note_visibility") if source_pack_id is not None else "staff_only",
    }
    packet_rubric = dict(rubric)
    packet_rubric.pop("owner_tenant_id", None)
    packet_rubric.pop("is_global", None)
    packet = EvidencePacket(
        packet_id=packet_id,
        tenant_id=tenant_id,
        session_id=session.id,
        schema_version=EVIDENCE_PACKET_SCHEMA_VERSION,
        continuity_ids=continuity,
        governance=governance,
        source_pack=pack if source_pack_id is not None else None,
        generation=generation,
        case_spec=case,
        rubric=packet_rubric,
        submission={
            "submission_id": str(session.id),
            "final_response": session.final_response,
            "submitted_at": session.updated_at.isoformat(),
            "policy": session.policy,
        },
        score=report.score_result.model_dump(
            mode="json",
            exclude={"adaptive_feedback_pair"},
        ),
        review=review.model_dump(mode="json"),
        calibration=calibration,
        evidence_slice={
            "store": "event_logs",
            "session_id": str(session_id),
            "stream_position": stream_position,
            "event_count": len(stream.events),
        },
        created_at=_now(),
    )
    store.evidence_packets[packet_id] = {
        "packet_id": str(packet.packet_id),
        "tenant_id": tenant_id,
        "session_id": str(session.id),
        "schema_version": packet.schema_version,
        "continuity_ids": packet.continuity_ids.model_dump(mode="json"),
        "packet": packet.model_dump(mode="json", by_alias=True),
        "created_at": packet.created_at.isoformat(),
    }
    return packet


def get_evidence_packet(packet_id: UUID, tenant_id: str) -> EvidencePacket | None:
    payload = store.evidence_packets.get(packet_id)
    if payload is None or payload.get("tenant_id") != tenant_id:
        return None
    # L539: a packet over a retired score answers 409.
    protocol = packet_protocol(payload["packet"])
    if protocol is not None:
        raise ScoringProtocolRetiredError(protocol)
    # The stored packet keeps its score as exported (candidate-data.zip); hiring roles read it without
    # model confidence at any depth (AGENTS.md).
    return EvidencePacket.model_validate(without_confidence_fields(payload["packet"]))
