"""Candidate runtime memory reindex and session digest job adapters."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.models.jobs import JobRunModel
from app.services.memory import memory_projection_service, session_digest_service


def _handle_memory_reindex(job: JobRunModel) -> dict[str, Any]:
    from app.services.jobs import _audit_system

    reindexed = memory_projection_service.reindex_tenant(job.tenant_id)
    _audit_system(
        job.tenant_id,
        "memory_reindex",
        "tenant",
        job.tenant_id,
        {"reindexed_entries": reindexed},
    )
    return {"tenant_id": job.tenant_id, "reindexed_entries": reindexed}


def _handle_session_digest_refresh(job: JobRunModel) -> dict[str, Any]:
    from app.services.jobs import _audit_system

    session_id = UUID(job.request_payload["session_id"])
    digest = session_digest_service.refresh(session_id, tenant_id=job.tenant_id, force=True)
    _audit_system(
        job.tenant_id,
        "session_digest_refresh",
        "session",
        str(session_id),
        {"last_event_offset": digest.last_event_offset},
    )
    return digest.model_dump(mode="json")
