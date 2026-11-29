"""Build the existing operator candidate-data archive from selected tenant files."""

import io
from sqlalchemy import inspect as sqlalchemy_inspect
from typing import Any
from app.models.assessments import AssessmentParticipantModel
from app.models.email import EmailDeliveryModel
from app.services.retired_score_exports import RetiredScoreRows
import json
from zipfile import ZIP_DEFLATED, ZipFile

from app.services.export_serialization import validate_relative_archive_path as _validate_relative_archive_path


def build_candidate_archive(tenant_archives, identity_files, analytics_files, *, format_version):
    manifest_organizations = [
        {
            "archive_path": f"organizations/{index:04d}",
            "organization_id": organization.organization_id,
            "organization_name": organization.name,
            "organization_slug": organization.slug,
        }
        for index, (organization, _files) in enumerate(tenant_archives, start=1)
    ]
    buffer = io.BytesIO()
    with ZipFile(buffer, mode="w", compression=ZIP_DEFLATED) as archive:
        archive.writestr(
            "manifest.json",
            json.dumps(
                {
                    "credential_fields_excluded": [
                        "assessment_participants.launch_token_hash",
                        "email_deliveries.reserved_token_hash",
                    ],
                    "format_version": format_version,
                    "organizations": manifest_organizations,
                    "scope": "all candidate-related raw data across registered organizations",
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            ),
        )
        for path, body in {**identity_files, **analytics_files}.items():
            _validate_relative_archive_path(path)
            archive.writestr(path, body)
        for index, (organization, files) in enumerate(tenant_archives, start=1):
            prefix = f"organizations/{index:04d}"
            archive.writestr(
                f"{prefix}/organization.json",
                json.dumps(
                    {
                        "organization_id": organization.organization_id,
                        "organization_name": organization.name,
                        "organization_slug": organization.slug,
                    },
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                ),
            )
            for path, body in files.items():
                _validate_relative_archive_path(path)
                archive.writestr(f"{prefix}/{path}", body)
    return buffer.getvalue()


CREDENTIAL_COLUMNS = {
    AssessmentParticipantModel: frozenset({"launch_token_hash"}),
    EmailDeliveryModel: frozenset({"reserved_token_hash"}),
}


def add_candidate_table(
    files: dict[str, bytes],
    table_manifest: dict[str, dict[str, Any]],
    model: Any,
    rows: list[Any],
    retired: RetiredScoreRows,
) -> None:
    name = model.__tablename__
    excluded = CREDENTIAL_COLUMNS.get(model, frozenset())
    # L539 retirement.
    files[f"tables/{name}.jsonl"], table_manifest[name] = retired.table(model, rows, excluded)


def row_primary_values(rows: list[Any]) -> set[str]:
    values: set[str] = set()
    for row in rows:
        mapper = sqlalchemy_inspect(type(row))
        for column in mapper.primary_key:
            attribute = mapper.get_property_by_column(column)
            value = getattr(row, attribute.key)
            if value is not None:
                values.add(str(value))
    return values

