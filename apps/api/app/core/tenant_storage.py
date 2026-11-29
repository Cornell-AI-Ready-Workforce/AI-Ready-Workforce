"""Tenant-scoped object-storage path builder.

Export bundles and research export archives use these paths for object storage.
Build every object-storage key here. Writers trust the supplied key, and
object storage sits outside database row-level security.
The builder puts the tenant ID first and validates each segment.

Path convention::

    s3://aiw-operational/{tenant_id}/{kind}/{resource_id}[/...sub_parts]
"""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable


_DEFAULT_BUCKET = "aiw-operational"
_RESERVED_CHARS = {"/", "..", ""}


def _validate_segment(value: str, *, label: str) -> None:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string, got {type(value).__name__}")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{label} must not be empty")
    if stripped in _RESERVED_CHARS:
        raise ValueError(f"{label} {stripped!r} is reserved")
    if "/" in stripped or stripped.startswith(".") or "\x00" in stripped:
        raise ValueError(f"{label} {stripped!r} contains invalid characters")


@dataclass(frozen=True)
class TenantStorageWriteTarget:
    """Storage write descriptor with tenant-specific encryption metadata."""

    uri: str
    kms_key_id: str | None


@dataclass(frozen=True)
class TenantStoragePath:
    """Builds tenant-prefixed object-storage paths.

    >>> path = TenantStoragePath("tenant_a")
    >>> path.join("reports", "session_42", "summary.pdf")
    's3://aiw-operational/tenant_a/reports/session_42/summary.pdf'

    Refuses missing or malformed tenant ids and refuses path parts containing
    slashes, leading dots, or NULs::

    >>> TenantStoragePath("")
    Traceback (most recent call last):
    ...
    ValueError: tenant_id must not be empty

    >>> TenantStoragePath("tenant_a").join("..", "etc", "passwd")
    Traceback (most recent call last):
    ...
    ValueError: path part '..' is reserved
    """

    tenant_id: str
    bucket: str = _DEFAULT_BUCKET

    def __post_init__(self) -> None:
        _validate_segment(self.tenant_id, label="tenant_id")
        _validate_segment(self.bucket, label="bucket")

    def join(self, *parts: str) -> str:
        if not parts:
            raise ValueError("at least one path part is required")
        for part in parts:
            _validate_segment(part, label="path part")
        return f"s3://{self.bucket}/{self.tenant_id}/" + "/".join(p.strip() for p in parts)

    def write_target(self, *parts: str, kms_key_id_for: Callable[[str], str | None]) -> TenantStorageWriteTarget:
        """Return a tenant-prefixed URI plus the tenant's KMS key, if any."""
        return TenantStorageWriteTarget(
            uri=self.join(*parts),
            kms_key_id=kms_key_id_for(self.tenant_id),
        )

    def prefix(self) -> str:
        return f"s3://{self.bucket}/{self.tenant_id}/"
