from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
import shutil
from typing import Any, BinaryIO, Protocol
from urllib.parse import urlencode, urlparse

from app.core.config import get_settings
from app.core.tenant_storage import TenantStorageWriteTarget


class StorageWriteError(RuntimeError):
    """Raised when an object-storage write target or SDK call is invalid."""


@dataclass(frozen=True)
class ObjectStorageWriteResult:
    uri: str
    content_type: str
    byte_count: int
    kms_key_id: str | None
    etag: str | None = None
    version_id: str | None = None


class ObjectStorageWriter(Protocol):
    def put_bytes(
        self,
        target: TenantStorageWriteTarget,
        body: bytes,
        *,
        content_type: str,
        tags: dict[str, str] | None = None,
    ) -> ObjectStorageWriteResult: ...

    def put_file(
        self, target: TenantStorageWriteTarget, body: BinaryIO, *,
        content_type: str, tags: dict[str, str] | None = None,
    ) -> ObjectStorageWriteResult: ...


def _parse_s3_uri(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    if parsed.scheme != "s3":
        raise StorageWriteError(f"expected s3:// target, got {uri!r}")
    bucket = parsed.netloc
    key = parsed.path.lstrip("/")
    if not bucket or not key:
        raise StorageWriteError(f"expected s3://bucket/key target, got {uri!r}")
    return bucket, key


def build_s3_put_object_kwargs(
    target: TenantStorageWriteTarget,
    body: bytes,
    *,
    content_type: str,
    tags: dict[str, str] | None = None,
) -> dict[str, Any]:
    bucket, key = _parse_s3_uri(target.uri)
    kwargs: dict[str, Any] = {
        "Bucket": bucket,
        "Key": key,
        "Body": body,
        "ContentType": content_type,
    }
    if target.kms_key_id:
        kwargs["ServerSideEncryption"] = "aws:kms"
        kwargs["SSEKMSKeyId"] = target.kms_key_id
    if tags:
        kwargs["Tagging"] = urlencode(tags)
    return kwargs


class S3ObjectStorageWriter:
    def __init__(self, client: Any) -> None:
        self._client = client

    def put_bytes(
        self,
        target: TenantStorageWriteTarget,
        body: bytes,
        *,
        content_type: str,
        tags: dict[str, str] | None = None,
    ) -> ObjectStorageWriteResult:
        kwargs = build_s3_put_object_kwargs(target, body, content_type=content_type, tags=tags)
        response = self._client.put_object(**kwargs)
        return ObjectStorageWriteResult(
            uri=target.uri,
            content_type=content_type,
            byte_count=len(body),
            kms_key_id=target.kms_key_id,
            etag=response.get("ETag") if isinstance(response, dict) else None,
            version_id=response.get("VersionId") if isinstance(response, dict) else None,
        )

    def put_file(
        self, target: TenantStorageWriteTarget, body: BinaryIO, *,
        content_type: str, tags: dict[str, str] | None = None,
    ) -> ObjectStorageWriteResult:
        body.seek(0, 2)
        byte_count = body.tell()
        body.seek(0)
        kwargs = build_s3_put_object_kwargs(target, b"", content_type=content_type, tags=tags)
        bucket, key = kwargs.pop("Bucket"), kwargs.pop("Key")
        kwargs.pop("Body")
        self._client.upload_fileobj(body, bucket, key, ExtraArgs=kwargs)
        return ObjectStorageWriteResult(
            uri=target.uri, content_type=content_type, byte_count=byte_count, kms_key_id=target.kms_key_id,
        )


class LocalObjectStorageClient:
    """Persist the same logical bucket/tenant keys under a local QA root."""

    def __init__(self, root: str) -> None:
        self.root = (Path(__file__).resolve().parents[4] / Path(root).expanduser()).resolve()

    def _path(self, bucket: str, key: str) -> Path:
        path = (self.root / bucket / key).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise StorageWriteError("invalid local object storage path")
        return path

    def upload_fileobj(self, body: BinaryIO, bucket: str, key: str, *, ExtraArgs: dict) -> None:
        path = self._path(bucket, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("wb") as destination:
                shutil.copyfileobj(body, destination, length=64 * 1024)
        except BaseException:
            path.unlink(missing_ok=True)
            raise

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, **kwargs) -> dict:
        self.upload_fileobj(BytesIO(Body), Bucket, Key, ExtraArgs=kwargs)
        return {}

    def get_object(self, *, Bucket: str, Key: str) -> dict:
        return {"Body": self._path(Bucket, Key).open("rb")}

    def delete_object(self, *, Bucket: str, Key: str) -> None:
        self._path(Bucket, Key).unlink(missing_ok=True)


def object_storage_backend() -> str:
    settings = get_settings()
    backend = settings.object_storage_backend.strip().lower()
    if backend not in {"disabled", "s3", "local"}:
        raise StorageWriteError("unsupported object storage backend")
    if backend == "local" and not settings.object_storage_local_root.strip():
        raise StorageWriteError("local object storage root is required")
    return backend


def get_object_storage_writer() -> ObjectStorageWriter | None:
    client = _object_storage_client()
    return S3ObjectStorageWriter(client) if client is not None else None


def open_object_storage_object(uri: str) -> BinaryIO:
    client = _object_storage_client()
    if client is None:
        raise StorageWriteError("object storage is disabled")
    bucket, key = _parse_s3_uri(uri)
    return client.get_object(Bucket=bucket, Key=key)["Body"]


def delete_object_storage_object(uri: str) -> None:
    client = _object_storage_client()
    if client is None:
        raise StorageWriteError("object storage is disabled")
    bucket, key = _parse_s3_uri(uri)
    client.delete_object(Bucket=bucket, Key=key)


def _object_storage_client() -> Any:
    settings = get_settings()
    backend = object_storage_backend()
    if backend == "disabled":
        return None
    if backend == "local":
        return LocalObjectStorageClient(settings.object_storage_local_root)

    import boto3

    client_kwargs: dict[str, str] = {}
    if settings.object_storage_region:
        client_kwargs["region_name"] = settings.object_storage_region
    return boto3.client("s3", **client_kwargs)
