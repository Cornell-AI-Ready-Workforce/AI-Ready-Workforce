"""Research export job adapter and archive finalization callbacks."""

from __future__ import annotations

import json
from typing import Any

from app.db.router import get_session_for_tenant
from app.models.jobs import JobRunModel


def _handle_research_export(job: JobRunModel) -> dict[str, Any]:
    from app.services.research_export_jobs import build_research_export_job

    return build_research_export_job(job)


def _operator_safe_research_export_result(result: dict[str, Any], *, terminal: bool) -> dict[str, Any]:
    result.pop("uri", None)
    return result


def _audit_research_export_before_success_write(db: Any, job: JobRunModel, result: dict[str, Any]) -> None:
    from app.services.research_export_jobs import audit_research_export_job

    audit_research_export_job(db, job, result)


def _cleanup_research_export_job_result(tenant_id: str, job_id: str, result: dict[str, Any]) -> bool:
    return _cleanup_research_export_result(tenant_id=tenant_id, job_id=job_id, uri=result["uri"])


def _cleanup_research_export_result(*, tenant_id: str, job_id: str, uri: str) -> bool:
    """Return True for committed archives; cleanup failures must not stop the worker."""
    from app.services.jobs import logger
    from app.services.object_storage import delete_object_storage_object

    try:
        # A lost COMMIT acknowledgement must not delete the completed archive.
        with get_session_for_tenant(tenant_id) as db:
            current = db.get(JobRunModel, job_id)
            if current is not None and (current.result_payload or {}).get("uri") == uri:
                return current.status == "completed"
        delete_object_storage_object(uri)
    except Exception as exc:
        logger.warning(json.dumps({
            "event": "research_export_cleanup_failed", "job_id": job_id,
            "error_class": type(exc).__name__,
        }))
    return False
