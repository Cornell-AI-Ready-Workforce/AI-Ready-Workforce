from __future__ import annotations

import hashlib
from io import BytesIO
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import UserContext
from app.core.tenant_storage import TenantStoragePath
from app.db.router import get_session_for_tenant
from app.models.assessments import AssessmentRunModel
from app.models.jobs import JobRunModel
from app.schemas.audit import AuditLog
from app.services import object_storage, research_exports
from app.services.job_errors import stored_job_error_detail
from app.repositories.store import store
from app.services import tenant_storage


ResearchExportKind = Literal["raw", "derived"]
ResearchExportStatus = Literal["pending", "running", "retrying", "completed", "failed_permanent"]


class ResearchExportAccepted(BaseModel):
    job_id: str
    kind: ResearchExportKind
    status: ResearchExportStatus


class ResearchExportJobStatus(ResearchExportAccepted):
    error_code: str | None
    filename: str | None


def submit_research_export(*, run_id: UUID, kind: ResearchExportKind, user: UserContext) -> ResearchExportAccepted:
    from app.services.jobs import submit_job

    with get_session_for_tenant(user.tenant_id) as db:
        run = db.scalar(select(AssessmentRunModel.id).where(
            AssessmentRunModel.id == str(run_id),
            AssessmentRunModel.organization_id == user.tenant_id,
        ).with_for_update())
        if run is None:
            raise HTTPException(status_code=404, detail="assessment run not found")
        try:
            if object_storage.object_storage_backend() == "disabled":
                raise object_storage.StorageWriteError("object storage is disabled")
        except object_storage.StorageWriteError:
            raise HTTPException(status_code=503, detail={
                "error_code": "research_export_storage_unavailable",
                "detail": "Set AIW_OBJECT_STORAGE_BACKEND=s3 with a bucket and API/worker permissions, or local with AIW_OBJECT_STORAGE_LOCAL_ROOT shared by the API and worker.",
            }) from None
        jobs = select(JobRunModel).where(
            JobRunModel.tenant_id == user.tenant_id, JobRunModel.job_type == "research_export",
            JobRunModel.target_type == "assessment_run", JobRunModel.target_id == str(run_id),
            JobRunModel.request_payload["kind"].as_string() == kind,
        ).order_by(JobRunModel.created_at.desc())
        active = db.scalar(jobs.where(JobRunModel.status.in_(["pending", "running", "retrying"])).limit(1))
        if active is not None:
            return ResearchExportAccepted(job_id=active.id, kind=kind, status=active.status)
        previous = db.scalar(jobs.limit(1))
        accepted = submit_job(
            job_type="research_export", target_type="assessment_run", target_id=run_id,
            user=user, request_payload={"kind": kind, "actor_role": user.role},
            idempotency_key=f"research-export:{run_id}:{kind}:{previous.id if previous else 'initial'}",
        )
    return ResearchExportAccepted(job_id=str(accepted.job_id), kind=kind, status=accepted.status)


def get_research_export_job(*, tenant_id: str, run_id: UUID, job_id: UUID) -> JobRunModel:
    with get_session_for_tenant(tenant_id) as db:
        job = db.scalar(select(JobRunModel).where(
            JobRunModel.id == str(job_id), JobRunModel.tenant_id == tenant_id,
            JobRunModel.job_type == "research_export", JobRunModel.target_type == "assessment_run",
            JobRunModel.target_id == str(run_id),
        ))
        if job is None:
            raise HTTPException(status_code=404, detail="Research export not found.")
        db.expunge(job)
    return job


def research_export_job_status(*, tenant_id: str, run_id: UUID, job_id: UUID) -> ResearchExportJobStatus:
    job = get_research_export_job(tenant_id=tenant_id, run_id=run_id, job_id=job_id)
    code = (stored_job_error_detail(job.error_detail) or "").partition(";")[0].partition(":")[0]
    return ResearchExportJobStatus(
        job_id=job.id, kind=job.request_payload["kind"], status=job.status,
        error_code=code if code.startswith("research_export_") else job.error_code,
        filename=job.result_payload["filename"] if job.status == "completed" else None,
    )


def build_research_export_job(job: JobRunModel) -> dict:
    writer = object_storage.get_object_storage_writer()
    if writer is None:
        raise RuntimeError("research_export_storage_unavailable")
    kind = job.request_payload["kind"]
    run_id = UUID(job.target_id)
    filename = f"assessment-run-{run_id}-research-{kind}.zip"
    # Attempt-specific objects prevent a superseded lease from replacing a completed archive.
    target = TenantStoragePath(job.tenant_id, bucket=get_settings().object_storage_bucket).write_target(
        "research-exports", str(run_id), job.id, str(job.attempt_count), filename,
        kms_key_id_for=tenant_storage.tenant_kms_key_id,
    )
    try:
        if kind == "raw":
            archive = research_exports.build_raw_research_export(run_id=run_id, tenant_id=job.tenant_id)
        elif kind == "derived":
            archive = BytesIO(research_exports.build_derived_research_export(run_id=run_id, tenant_id=job.tenant_id))
        else:
            raise ValueError("research_export_kind_invalid")
    except research_exports.ResearchExportSensitiveDataError:
        raise PermissionError("research_export_sensitive_data") from None
    except research_exports.ResearchExportNotFoundError:
        raise ValueError("research_export_run_not_found") from None

    with archive:
        digest = hashlib.sha256()
        while chunk := archive.read(64 * 1024):
            digest.update(chunk)
        archive.seek(0)
        try:
            written = writer.put_file(target, archive, content_type="application/zip", tags={"aiw-retention": "research-export"})
        except Exception:
            raise RuntimeError("research_export_storage_unavailable") from None
    # schema_version marks an archive built with retired scores cut (L539); the download refuses a result without it.
    return {"uri": written.uri, "filename": filename, "byte_count": written.byte_count, "sha256": digest.hexdigest(),
            "schema_version": research_exports.RESEARCH_EXPORT_SCHEMA_VERSION}


def audit_research_export_job(db: Session, job: JobRunModel, result: dict) -> None:
    kind = job.request_payload["kind"]
    if job.request_payload["actor_role"] == "platform_operator":
        from app.db.platform_operator_audit import append_platform_operator_audit

        append_platform_operator_audit(
            actor_subject=job.created_by,
            action=f"operator_assessment_run_research_{kind}_export",
            outcome="success", target_tenant_id=job.tenant_id,
            request_id=job.id, deduplicate=True,
        )
    else:
        store.audit_logs.append_in_session(db, AuditLog(
            tenant_id=job.tenant_id, actor_role=job.request_payload["actor_role"],
            action="export", resource_type=f"assessment_run_research_{kind}", resource_id=job.target_id,
            metadata={"format": "zip", "sha256": result["sha256"]},
        ).model_dump(mode="json"))
