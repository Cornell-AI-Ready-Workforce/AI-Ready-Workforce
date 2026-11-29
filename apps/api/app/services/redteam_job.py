"""Redteam job adapter and audit persistence."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.models.jobs import JobRunModel
from app.services.redteam import run_redteam
from app.repositories.store import store


def _handle_redteam(job: JobRunModel) -> dict[str, Any]:
    from app.services.jobs import _audit_system

    target_type = str(job.request_payload["target_type"])
    target_id = UUID(job.request_payload["target_id"])
    result = run_redteam(
        tenant_id=job.tenant_id,
        target_type=target_type,
        target_id=target_id,
        created_by=job.created_by,
        submitted_job_id=UUID(job.id),
        request_id=job.request_payload.get("request_id"),
    )
    store.redteam_runs[result.id] = result.model_dump(mode="json")
    _audit_system(job.tenant_id, "run", "redteam", str(result.id), {"target_type": target_type, "target_id": str(target_id)})
    return result.model_dump(mode="json")
