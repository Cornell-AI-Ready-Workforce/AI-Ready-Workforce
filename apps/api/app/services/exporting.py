from __future__ import annotations

import json
from uuid import UUID

from app.core.config import get_settings
from app.core.tenant_storage import TenantStoragePath
from app.schemas.contracts import ExportBundle, Report
from app.services.object_storage import (
    ObjectStorageWriteResult,
    ObjectStorageWriter,
    get_object_storage_writer,
)
from app.services.public_scores import public_report
from app.services import tenant_storage

EXPORT_SCHEMA_VERSION = "2.0.0"
EXPORT_CSV_HEADERS = [
    "session_id",
    "needs_human_review",
    "query_error_rate",
    "ai_prompt_count",
    "policy_violation_count",
]
PROHIBITED_EXPORT_FIELDS = frozenset(
    {
        "candidate_email",
        "candidate_name",
        "code",
        "final_response",
        "instruction",
        "message",
        "outputs",
        "participant_email",
        "participant_label",
        "payload",
        "query",
        "reply",
    }
)


def assert_export_headers_safe(headers: list[str] | tuple[str, ...]) -> None:
    prohibited = sorted(set(headers) & PROHIBITED_EXPORT_FIELDS)
    if prohibited:
        raise RuntimeError(f"export_headers_contain_direct_pii:{','.join(prohibited)}")


def build_export(run_id: UUID, report: Report) -> ExportBundle:
    score = report.score_result
    required_metric_types = {
        "query_error_rate": (int, float),
        "ai_prompt_count": (int,),
        "policy_violation_count": (int,),
    }
    for metric_name, accepted_types in required_metric_types.items():
        if metric_name not in score.objective_metrics:
            raise RuntimeError(f"export_metric_missing:{metric_name}")
        metric_value = score.objective_metrics[metric_name]
        if isinstance(metric_value, bool) or not isinstance(metric_value, accepted_types):
            raise RuntimeError(f"export_metric_invalid:{metric_name}")

    csv_headers = list(EXPORT_CSV_HEADERS)
    assert_export_headers_safe(csv_headers)
    csv_values = [
        str(report.session_id),
        str(score.needs_human_review),
        str(score.objective_metrics["query_error_rate"]),
        str(score.objective_metrics["ai_prompt_count"]),
        str(score.objective_metrics["policy_violation_count"]),
    ]
    csv = ",".join(csv_headers) + "\n" + ",".join(csv_values)

    tableau_schema = {
        "table": "aiw_scores",
        "fields": [
            {"name": "session_id", "type": "string"},
            {"name": "needs_human_review", "type": "bool"},
            {"name": "query_error_rate", "type": "float"},
            {"name": "ai_prompt_count", "type": "int"},
            {"name": "policy_violation_count", "type": "int"},
        ],
    }

    return ExportBundle(
        run_id=run_id,
        schema_version=EXPORT_SCHEMA_VERSION,
        csv_headers=csv_headers,
        csv=csv,
        json_payload=json.loads(public_report(report).model_dump_json()),
        tableau_schema=tableau_schema,
    )


def persist_export_bundle(
    tenant_id: str,
    bundle: ExportBundle,
    *,
    writer: ObjectStorageWriter | None = None,
) -> list[ObjectStorageWriteResult]:
    storage_writer = writer or get_object_storage_writer()
    if storage_writer is None:
        return []

    storage_path = TenantStoragePath(
        tenant_id,
        bucket=get_settings().object_storage_bucket,
    )
    bundle_json = bundle.model_dump_json(by_alias=True).encode("utf-8")
    csv_body = bundle.csv.encode("utf-8")

    return [
        storage_writer.put_bytes(
            storage_path.write_target(
                "exports", str(bundle.run_id), "bundle.json", kms_key_id_for=tenant_storage.tenant_kms_key_id
            ),
            bundle_json,
            content_type="application/json",
        ),
        storage_writer.put_bytes(
            storage_path.write_target(
                "exports", str(bundle.run_id), "scores.csv", kms_key_id_for=tenant_storage.tenant_kms_key_id
            ),
            csv_body,
            content_type="text/csv",
        ),
    ]
