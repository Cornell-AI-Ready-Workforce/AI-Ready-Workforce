"""Write the operator candidate-data archive: the manifest, one section for each organization, the shared files."""

from collections.abc import Callable, Iterable
from typing import Any
from app.models.assessments import AssessmentParticipantModel
from app.models.email import EmailDeliveryModel
from app.services.retired_score_exports import RetiredScoreRows
import json
import time
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from app.services.export_serialization import validate_relative_archive_path as _validate_relative_archive_path

ArchiveWriter = Callable[[str, Iterable[bytes]], None]


def archive_writer(archive: ZipFile, prefix: str = "") -> ArchiveWriter:
    """Write each member chunk by chunk, so the archive never holds a whole table in memory."""

    def write(path: str, chunks: Iterable[bytes]) -> None:
        _validate_relative_archive_path(path)
        info = ZipInfo(prefix + path, date_time=time.localtime()[:6])
        info.compress_type = ZIP_DEFLATED
        with archive.open(info, mode="w", force_zip64=True) as member:
            for chunk in chunks:
                member.write(chunk)

    return write


def _json_body(value: dict[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")


def _section(index: int) -> str:
    return f"organizations/{index:04d}"


def write_archive_manifest(archive: ZipFile, organizations: list[Any], *, format_version: str) -> None:
    archive_writer(archive)("manifest.json", [_json_body({
        "credential_fields_excluded": [
            "assessment_participants.launch_token_hash",
            "email_deliveries.reserved_token_hash",
        ],
        "format_version": format_version,
        "organizations": [
            {
                "archive_path": _section(index),
                "organization_id": organization.organization_id,
                "organization_name": organization.name,
                "organization_slug": organization.slug,
            }
            for index, organization in enumerate(organizations, start=1)
        ],
        "scope": "all candidate-related raw data across registered organizations",
    })])


def organization_writer(archive: ZipFile, index: int, organization: Any) -> ArchiveWriter:
    write = archive_writer(archive, f"{_section(index)}/")
    write("organization.json", [_json_body({
        "organization_id": organization.organization_id,
        "organization_name": organization.name,
        "organization_slug": organization.slug,
    })])
    return write


CREDENTIAL_COLUMNS = {
    AssessmentParticipantModel: frozenset({"launch_token_hash"}),
    EmailDeliveryModel: frozenset({"reserved_token_hash"}),
}


def write_candidate_table(
    write: ArchiveWriter, model: Any, batches: Iterable[Iterable[Any]], retired: RetiredScoreRows,
) -> dict[str, Any]:
    """Write the jsonl body of one table and return its manifest entry."""
    excluded = CREDENTIAL_COLUMNS.get(model, frozenset())
    # L539 retirement. An empty table still has its columns in the manifest.
    _body, entry = retired.table(model, [], excluded)

    def chunks() -> Iterable[bytes]:
        for batch in batches:
            body, part = retired.table(model, list(batch), excluded)
            entry["row_count"] += part["row_count"]
            yield body

    write(f"tables/{model.__tablename__}.jsonl", chunks())
    return entry
