"""An in-memory writer of the research export archive, independent of the streaming writer that it checks."""

from __future__ import annotations

import hashlib
import io
from typing import Any
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from app.services.research_exports import (
    _FIXED_ZIP_TIMESTAMP, _assert_token_free, _event_digest, _manifest_body, _schema_files, records_jsonl,
)


def _archive_bytes(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with ZipFile(buffer, mode="w", compression=ZIP_DEFLATED) as archive:
        for path, body in sorted(files.items()):
            info = ZipInfo(filename=path, date_time=_FIXED_ZIP_TIMESTAMP)
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            archive.writestr(info, body)
    return buffer.getvalue()


def in_memory_research_export(
    *,
    run_id: UUID,
    export_kind: str,
    sessions: list[dict[str, Any]],
    records: dict[str, list[dict[str, Any]]],
    record_class_notes: dict[str, str] | None = None,
) -> bytes:
    if export_kind == "raw":
        events_by_session = {item["session_id"]: [] for item in sessions}
        for event in records["events"]:
            events_by_session[event["session_id"]].append(event)
        sessions = [{**item, "event_digest": _event_digest(events_by_session[item["session_id"]])} for item in sessions]
    _assert_token_free(sessions, location="manifest.sessions")
    for record_class, rows in records.items():
        _assert_token_free(rows, location=f"records.{record_class}")

    data_files = {
        f"records/{record_class}.jsonl": records_jsonl(rows) for record_class, rows in sorted(records.items())
    }
    schema_files = _schema_files(export_kind, records)
    manifest_body = _manifest_body(
        run_id=run_id,
        export_kind=export_kind,
        sessions=sessions,
        files={
            **{path: {"sha256": hashlib.sha256(body).hexdigest()} for path, body in schema_files.items()},
            **{
            path: {
                "row_count": len(records[path.removeprefix("records/").removesuffix(".jsonl")]),
                "sha256": hashlib.sha256(body).hexdigest(),
            }
            for path, body in data_files.items()
            },
        },
        record_class_notes=record_class_notes,
    )
    return _archive_bytes({"manifest.json": manifest_body, **data_files, **schema_files})
