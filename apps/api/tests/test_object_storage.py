from __future__ import annotations

from uuid import uuid4

from app.core.tenant_storage import TenantStorageWriteTarget
from app.schemas.contracts import ExportBundle
from app.repositories.store import store


def test_s3_writer_passes_kms_metadata_to_sdk_call() -> None:
    from app.services.object_storage import S3ObjectStorageWriter

    calls: list[dict] = []

    class FakeS3Client:
        def put_object(self, **kwargs):
            calls.append(kwargs)
            return {"ETag": '"etag-1"', "VersionId": "version-1"}

    writer = S3ObjectStorageWriter(FakeS3Client())
    result = writer.put_bytes(
        TenantStorageWriteTarget(
            uri="s3://aiw-operational/tenant_alpha/exports/run-1/bundle.json",
            kms_key_id="arn:aws:kms:us-east-1:123:key/tenant-alpha",
        ),
        b'{"ok": true}',
        content_type="application/json",
        tags={"aiw-retention": "research-export"},
    )

    assert calls == [
        {
            "Bucket": "aiw-operational",
            "Key": "tenant_alpha/exports/run-1/bundle.json",
            "Body": b'{"ok": true}',
            "ContentType": "application/json",
            "ServerSideEncryption": "aws:kms",
            "SSEKMSKeyId": "arn:aws:kms:us-east-1:123:key/tenant-alpha",
            "Tagging": "aiw-retention=research-export",
        }
    ]
    assert result.uri == "s3://aiw-operational/tenant_alpha/exports/run-1/bundle.json"
    assert result.kms_key_id == "arn:aws:kms:us-east-1:123:key/tenant-alpha"
    assert result.etag == '"etag-1"'
    assert result.version_id == "version-1"


def test_local_storage_refuses_paths_outside_root(monkeypatch, tmp_path):
    import pytest

    from app.core.config import get_settings
    from app.services.object_storage import StorageWriteError, get_object_storage_writer

    monkeypatch.setattr(get_settings(), "object_storage_backend", "local")
    monkeypatch.setattr(get_settings(), "object_storage_local_root", str(tmp_path / "storage"))
    writer = get_object_storage_writer()
    with pytest.raises(StorageWriteError, match="invalid local object storage path"):
        writer.put_bytes(TenantStorageWriteTarget("s3://bucket/../../outside", None), b"private", content_type="application/zip")
    assert not (tmp_path / "outside").exists()


def test_relative_local_storage_root_is_independent_of_working_directory(monkeypatch, tmp_path):
    import os
    from pathlib import Path

    from app.services.object_storage import LocalObjectStorageClient

    repo_root = Path(__file__).resolve().parents[3]
    absolute_root = tmp_path / "storage"
    relative_root = os.path.relpath(absolute_root, repo_root)
    monkeypatch.chdir(repo_root)
    api = LocalObjectStorageClient(relative_root)
    api.put_object(Bucket="bucket", Key="tenant/export.zip", Body=b"archive")
    monkeypatch.chdir(repo_root / "apps/api")
    worker = LocalObjectStorageClient(relative_root)
    assert api.root == worker.root == absolute_root
    with worker.get_object(Bucket="bucket", Key="tenant/export.zip")["Body"] as archive:
        assert archive.read() == b"archive"


def test_s3_writer_rejects_non_s3_targets() -> None:
    from app.services.object_storage import S3ObjectStorageWriter, StorageWriteError

    class FakeS3Client:
        def put_object(self, **kwargs):
            raise AssertionError("put_object should not be called")

    writer = S3ObjectStorageWriter(FakeS3Client())

    try:
        writer.put_bytes(
            TenantStorageWriteTarget(uri="file:///tmp/export.json", kms_key_id=None),
            b"{}",
            content_type="application/json",
        )
    except StorageWriteError as exc:
        assert "expected s3://" in str(exc)
    else:
        raise AssertionError("expected StorageWriteError")


def test_persist_export_bundle_builds_tenant_kms_storage_targets(client) -> None:
    from app.services.exporting import persist_export_bundle
    from app.services.object_storage import ObjectStorageWriteResult

    writes: list[dict] = []

    class FakeWriter:
        def put_bytes(self, target, body: bytes, *, content_type: str):
            writes.append(
                {
                    "uri": target.uri,
                    "kms_key_id": target.kms_key_id,
                    "body": body,
                    "content_type": content_type,
                }
            )
            return ObjectStorageWriteResult(
                uri=target.uri,
                content_type=content_type,
                byte_count=len(body),
                kms_key_id=target.kms_key_id,
            )

    store.tenant_databases["tenant_alpha"] = {
        "tenant_id": "tenant_alpha",
        "connection_url": "postgresql+psycopg://owner:secret@db/alpha",
        "kms_key_id": "kms-key-alpha",
    }
    run_id = uuid4()
    bundle = ExportBundle(
        run_id=run_id,
        schema_version="1.0.0",
        csv_headers=["session_id"],
        csv="session_id\nsession-1",
        json={"session_id": "session-1"},
        tableau_schema={"table": "aiw_scores"},
    )

    results = persist_export_bundle("tenant_alpha", bundle, writer=FakeWriter())

    assert [item.content_type for item in results] == ["application/json", "text/csv"]
    assert writes[0]["uri"] == f"s3://aiw-operational/tenant_alpha/exports/{run_id}/bundle.json"
    assert writes[1]["uri"] == f"s3://aiw-operational/tenant_alpha/exports/{run_id}/scores.csv"
    assert {item["kms_key_id"] for item in writes} == {"kms-key-alpha"}
    assert writes[0]["body"] == bundle.model_dump_json(by_alias=True).encode("utf-8")
    assert writes[1]["body"] == b"session_id\nsession-1"
