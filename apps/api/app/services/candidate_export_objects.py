"""The session export objects (bundle.json, scores.csv) of one tenant's candidate-data export."""

from __future__ import annotations

from app.core.config import get_settings
from app.services.export_serialization import validate_relative_archive_path as _validate_relative_archive_path


def candidate_object_storage_files(
    tenant_id: str,
    export_run_ids: set[str],
) -> dict[str, bytes]:
    settings = get_settings()
    backend = settings.object_storage_backend.strip().lower()
    if backend == "disabled" or not export_run_ids:
        return {}
    if backend != "s3":
        raise RuntimeError("unsupported candidate object-storage backend")

    import boto3

    client_kwargs: dict[str, str] = {}
    if settings.object_storage_region:
        client_kwargs["region_name"] = settings.object_storage_region
    client = boto3.client("s3", **client_kwargs)
    paginator = client.get_paginator("list_objects_v2")
    files: dict[str, bytes] = {}
    for export_run_id in sorted(export_run_ids):
        prefix = f"{tenant_id}/exports/{export_run_id}/"
        for page in paginator.paginate(
            Bucket=settings.object_storage_bucket,
            Prefix=prefix,
        ):
            for item in page.get("Contents", []):
                key = item.get("Key")
                if not isinstance(key, str) or not key.startswith(prefix):
                    raise RuntimeError("candidate export object has an invalid key")
                relative_path = key.removeprefix(prefix)
                _validate_relative_archive_path(relative_path)
                response = client.get_object(
                    Bucket=settings.object_storage_bucket,
                    Key=key,
                )
                body = response.get("Body")
                if body is None or not hasattr(body, "read"):
                    raise RuntimeError("candidate export object has no readable body")
                close = getattr(body, "close", None)
                try:
                    content = body.read()
                finally:
                    if callable(close):
                        close()
                if not isinstance(content, bytes):
                    raise RuntimeError("candidate export object returned a non-bytes body")
                files[f"object_storage/exports/{export_run_id}/{relative_path}"] = content
    return files
