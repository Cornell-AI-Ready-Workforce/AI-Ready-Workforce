from datetime import datetime, timezone

from sqlalchemy import select

from app.core.audit_hash import compute_audit_entry_hash
from app.db.session import SessionLocal
from app.models.events import AuditLogModel
from app.services.audit_integrity import _intact_length, verify_audit_chain


def test_audit_verify_follows_hash_links_when_entries_share_timestamp():
    created_at = datetime(2026, 5, 24, 12, 0, tzinfo=timezone.utc)
    first = {
        "id": "entry-a",
        "tenant_id": "tenant_a",
        "actor_role": "admin",
        "action": "create",
        "resource_type": "case",
        "resource_id": "case-1",
        "metadata": {"title": "First"},
        "prev_hash": "GENESIS",
        "created_at": created_at,
    }
    first["entry_hash"] = compute_audit_entry_hash(
        prev_hash=first["prev_hash"],
        entry_id=first["id"],
        tenant_id=first["tenant_id"],
        actor_role=first["actor_role"],
        action=first["action"],
        resource_type=first["resource_type"],
        resource_id=first["resource_id"],
        metadata=first["metadata"],
        created_at=created_at,
    )
    second = {
        "id": "entry-b",
        "tenant_id": "tenant_a",
        "actor_role": "reviewer",
        "action": "approve",
        "resource_type": "case",
        "resource_id": "case-1",
        "metadata": {"status": "approved"},
        "prev_hash": first["entry_hash"],
        "created_at": created_at,
    }
    second["entry_hash"] = compute_audit_entry_hash(
        prev_hash=second["prev_hash"],
        entry_id=second["id"],
        tenant_id=second["tenant_id"],
        actor_role=second["actor_role"],
        action=second["action"],
        resource_type=second["resource_type"],
        resource_id=second["resource_id"],
        metadata=second["metadata"],
        created_at=created_at,
    )

    result = verify_audit_chain([second, first])

    assert result.valid is True
    assert result.checked_entries == 2
    assert _intact_length([]) == 0
    rows = [{**row, "created_at": row["created_at"].isoformat()} for row in (first, second)]
    assert _intact_length(rows) == _intact_length(reversed(rows)) == 2
    assert _intact_length(rows[1:]) is None
    assert _intact_length([*rows, rows[1]]) is None
    assert _intact_length([rows[1], rows[1], rows[0]]) is None
    assert _intact_length([{**rows[0], "action": "tampered"}, rows[1]]) is None


def test_audit_entries_include_hash_chain(client, admin_headers):
    created = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Audit Hash Case",
            "scenario": "Check audit hash chain",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
        },
    )
    assert created.status_code == 201

    logs = client.get("/v1/audit-logs", headers=admin_headers)
    assert logs.status_code == 200
    items = logs.json()["items"]
    assert len(items) >= 1
    assert items[0]["entry_hash"]
    assert items[0]["prev_hash"]

    verify = client.get("/v1/audit-logs/verify", headers=admin_headers)
    assert verify.status_code == 200
    payload = verify.json()
    assert payload["valid"] is True
    assert payload["checked_entries"] >= 1


def test_audit_verify_detects_tampering(client, admin_headers):
    created = client.post(
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Tamper Case",
            "scenario": "Tamper detection",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
        },
    )
    assert created.status_code == 201

    with SessionLocal() as db:
        row = db.execute(select(AuditLogModel).order_by(AuditLogModel.created_at.asc())).scalars().first()
        assert row is not None
        row.metadata_json = {"tampered": True}
        db.commit()

    verify = client.get("/v1/audit-logs/verify", headers=admin_headers)
    assert verify.status_code == 200
    payload = verify.json()
    assert payload["valid"] is False
    assert payload["error_code"] == "audit_chain_invalid"
