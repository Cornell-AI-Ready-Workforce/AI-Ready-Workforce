from __future__ import annotations

from datetime import datetime, timedelta, timezone
from os import SEEK_END
from typing import BinaryIO
from uuid import UUID

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from starlette.types import Receive, Scope, Send

from app.services.object_storage import open_object_storage_object
from app.services.research_export_jobs import get_research_export_job


def download_research_export(*, tenant_id: str, run_id: UUID, job_id: UUID) -> ResearchExportStreamingResponse:
    job = get_research_export_job(tenant_id=tenant_id, run_id=run_id, job_id=job_id)
    if job.status != "completed":
        raise HTTPException(status_code=409, detail={
            "error_code": "research_export_not_ready",
            "detail": "Research export is not completed. Check the job status before downloading.",
        })
    completed_at = job.completed_at
    if completed_at is not None:
        completed_at = completed_at.replace(tzinfo=timezone.utc) if completed_at.tzinfo is None else completed_at.astimezone(timezone.utc)
    result = job.result_payload
    # L539: a result without schema_version names an archive built before retired scores were cut from exports.
    if (
        completed_at is None or completed_at < datetime.now(timezone.utc) - timedelta(hours=24)
        or result is None or "schema_version" not in result
    ):
        raise HTTPException(status_code=410, detail={
            "error_code": "research_export_expired",
            "detail": "Research export expired. Submit a new export job.",
        })
    try:
        body = open_object_storage_object(result["uri"])
    except Exception:
        raise HTTPException(status_code=503, detail={
            "error_code": "research_export_storage_unavailable",
            "detail": "Research export could not read storage. Check the bucket and API storage permissions, then retry.",
        }) from None
    return ResearchExportStreamingResponse(
        body, filename=result["filename"], size=result["byte_count"], sha256=result["sha256"],
    )


def download_temporary_file(file: BinaryIO, *, filename: str, media_type: str) -> ResearchExportStreamingResponse:
    """Stream a local file and close it, which deletes it, when the response ends."""
    size = file.seek(0, SEEK_END)
    file.seek(0)
    return ResearchExportStreamingResponse(file, filename=filename, size=size, media_type=media_type)


class ResearchExportStreamingResponse(StreamingResponse):
    def __init__(self, archive: BinaryIO, *, filename: str, size: int, sha256: str | None = None,
                 media_type: str = "application/zip") -> None:
        self.archive = archive
        try:
            super().__init__(
                self._chunks(),
                media_type=media_type,
                headers={
                    "Cache-Control": "private, no-store, max-age=0",
                    "Content-Disposition": f'attachment; filename="{filename}"',
                    "Content-Length": str(size),
                    **({"X-Export-Sha256": sha256} if sha256 else {}),
                },
            )
        except BaseException:
            archive.close()
            raise

    def _chunks(self):
        with self.archive:
            while chunk := self.archive.read(64 * 1024):
                yield chunk

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.archive.close()
