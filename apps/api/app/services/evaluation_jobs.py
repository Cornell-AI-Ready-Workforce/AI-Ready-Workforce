"""Evaluation job adapters for reports, evidence, fairness, and candidate feedback."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

from app.models.jobs import JobRunModel
from app.schemas.contracts import InterpretationRequest
from app.schemas.fairness import FairnessSmokeRunCreate
from app.schemas.memory import MemoryAssemblerRequest
from app.services.context_injection import append_context_trace
from app.services.evaluation_job_support import get_evaluator_provider
from app.services.evidence_packets import build_evidence_packet
from app.services.exporting import build_export, persist_export_bundle
from app.services.fairness import create_fairness_smoke_run
from app.services.interpretation_views import create_interpretation_view
from app.services.memory import memory_assembler
from app.repositories.runtime import scoring_repository, session_repository


def _handle_export_session(job: JobRunModel) -> dict[str, Any]:
    from app.services.jobs import _audit_system

    session_id = UUID(job.request_payload["session_id"])
    session = session_repository.get_session(session_id)
    if session is None:
        raise RuntimeError("session_not_found")
    if session.tenant_id != job.tenant_id:
        raise RuntimeError("session_not_found")
    if session.status == "void" or session.is_preview:
        raise ValueError("session_not_exportable")

    report = scoring_repository.get_report(session_id)
    if report is None:
        raise RuntimeError("report_not_found")

    run_id = uuid4()
    scoring_repository.save_export_run(run_id, session_id)
    bundle = build_export(run_id, report)
    storage_writes = persist_export_bundle(job.tenant_id, bundle)
    # Object-storage persistence is optional archival: the export bundle is
    # always saved and retrievable via /v1/exports/{run_id}. When object storage
    # is disabled the bundle is NOT archived — record that explicitly (rule 6:
    # no silent degrade) so a non-archived export is never mistaken for a durably
    # persisted one. Production forbids disabled storage (validate_runtime_env),
    # so this flag is True on every real deployment.
    audit_metadata: dict[str, Any] = {
        "run_id": str(run_id),
        "storage_persisted": bool(storage_writes),
    }
    if storage_writes:
        audit_metadata["storage_uris"] = [item.uri for item in storage_writes]
        audit_metadata["storage_kms_applied"] = all(item.kms_key_id for item in storage_writes)
    _audit_system(job.tenant_id, "export", "session", str(session_id), audit_metadata)
    return bundle.model_dump(mode="json", by_alias=True)


def _handle_evidence_packet(job: JobRunModel) -> dict[str, Any]:
    from app.services.jobs import _audit_system

    session_id = UUID(job.request_payload["session_id"])
    packet = build_evidence_packet(session_id, job.tenant_id)
    _audit_system(
        job.tenant_id,
        "export",
        "evidence_packet",
        str(packet.packet_id),
        {"session_id": str(session_id)},
    )
    return {
        "packet_id": str(packet.packet_id),
        "session_id": str(packet.session_id),
        "schema_version": packet.schema_version,
    }


def _handle_interpretation_generate(job: JobRunModel) -> dict[str, Any]:
    from app.services.jobs import _audit_system

    session_id = UUID(job.request_payload["session_id"])
    request_payload = InterpretationRequest.model_validate(job.request_payload["interpretation_request"])
    view = create_interpretation_view(session_id, request_payload, tenant_id=job.tenant_id)
    assembled = memory_assembler.assemble(
        MemoryAssemblerRequest(
            tenant_id=job.tenant_id,
            actor_role="hiring_specialist",
            consumer="evaluator",
            query_text=" ".join(request_payload.focus_dimensions) or "interpretation analysis",
            session_id=session_id,
        )
    )
    append_context_trace(
        session_id=session_id,
        tenant_id=job.tenant_id,
        agent_type="evaluator",
        actor_role="system",
        mode="analysis",
        context_keys=["task_rubric", "score_result", "interpretation_request"],
        policy_version=None,
        memory_entry_ids=assembled.memory_entry_ids,
        chunk_ids=assembled.chunk_ids,
        ranking_features=assembled.ranking_features,
        query_text=assembled.query_text,
        token_budget=assembled.token_budget,
    )
    _audit_system(
        job.tenant_id,
        "interpret",
        "report",
        str(session_id),
        {"view_id": str(view.view_id)},
    )
    return view.model_dump(mode="json")


def _handle_fairness_smoke_run(job: JobRunModel) -> dict[str, Any]:
    from app.services.jobs import _audit_system

    payload = FairnessSmokeRunCreate.model_validate(job.request_payload)
    run = create_fairness_smoke_run(
        job.tenant_id,
        payload,
        created_by=job.created_by,
        submitted_job_id=UUID(job.id),
        request_id=job.request_payload.get("request_id"),
    )
    _audit_system(
        job.tenant_id,
        "fairness_smoke_run",
        "fairness",
        str(run.id),
        {"scope": run.scope, "sample_size": run.evidence_refs["sample_size"]},
    )
    return run.model_dump(mode="json")


def _handle_feedback_chat_reply(job: JobRunModel) -> dict[str, Any]:
    from app.services.feedback_chat import deliver_pending_reply

    return deliver_pending_reply(job)


def _handle_annotate_segments(job: JobRunModel) -> dict[str, Any]:
    from app.services.session_segments import classify_session_segments

    return classify_session_segments(job, provider_factory=lambda: get_evaluator_provider(tenant_id=job.tenant_id))
