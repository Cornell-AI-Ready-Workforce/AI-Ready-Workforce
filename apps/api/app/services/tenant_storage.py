from app.core.tenant_storage import _validate_segment


def tenant_kms_key_id(tenant_id: str) -> str | None:
    """Return the per-tenant KMS key registered for isolated-data writes."""
    _validate_segment(tenant_id, label="tenant_id")
    from app.repositories.store import store

    row = store.tenant_databases.get(tenant_id)
    if row is None:
        return None
    value = row.get("kms_key_id") if isinstance(row, dict) else getattr(row, "kms_key_id", None)
    return value if isinstance(value, str) and value.strip() else None
