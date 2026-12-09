from contextlib import nullcontext
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest

from app.core.audit_hash import compute_audit_entry_hash
from app.db.session import SessionLocal
from app.models.events import AuditLogModel
from app.services import audit_drill
from scripts import verify_tenant_audit_chain


def _entry(entry_id, prev_hash, day, *, tenant_id="tenant_a"):
    fields = {
        "prev_hash": prev_hash,
        "tenant_id": tenant_id,
        "actor_role": "admin",
        "action": "create",
        "resource_type": "case",
        "resource_id": "case-1",
        "created_at": datetime(2026, 5, day, tzinfo=timezone.utc),
    }
    entry_hash = compute_audit_entry_hash(entry_id=entry_id, metadata={}, **fields)
    return AuditLogModel(id=entry_id, entry_hash=entry_hash, metadata_json={}, **fields)


def test_nightly_verifier_accepts_entries_created_out_of_link_order(client):
    first = _entry("first", "GENESIS", 2)
    second = _entry("second", first.entry_hash, 1)
    with SessionLocal() as db:
        db.add_all([first, second])
        db.commit()

    assert audit_drill.verify_tenant_chain("tenant_a") == (True, [])


@pytest.mark.parametrize(
    ("damage", "expected_detail"),
    [
        ("changed_entry", "entry_hash_mismatch"),
        ("broken_link", "prev_hash_mismatch"),
        ("fork", "duplicate_prev_hash"),
        ("unreachable", "unreachable_from_genesis"),
        ("foreign_tenant", "foreign tenant"),
    ],
)
def test_nightly_verifier_names_the_bad_row(monkeypatch, damage, expected_detail):
    first = _entry("first", "GENESIS", 1)
    second = _entry("affected-row", first.entry_hash, 2)
    if damage == "changed_entry":
        second.action = "delete"
    elif damage == "broken_link":
        second = _entry(second.id, "missing-predecessor", 2)
    elif damage == "fork":
        second = _entry(second.id, "GENESIS", 2)
    elif damage == "unreachable":
        second.prev_hash = second.entry_hash
    else:
        second = _entry(second.id, first.entry_hash, 2, tenant_id="tenant_b")

    # The query and uniqueness constraint keep some corrupt streams out of the test database.
    db = Mock()
    db.execute.return_value.scalars.return_value.all.return_value = [second, first]
    monkeypatch.setattr(audit_drill, "get_session_for_tenant", lambda _tenant: nullcontext(db))

    ok, findings = audit_drill.verify_tenant_chain("tenant_a")

    assert not ok
    assert any(f"id={second.id}" in finding and expected_detail in finding for finding in findings)


@pytest.mark.parametrize(("valid", "status"), [(True, 0), (False, 1)])
def test_audit_verify_cli_keeps_exit_status_and_output(monkeypatch, capsys, valid, status):
    monkeypatch.setattr("sys.argv", ["verify_tenant_audit_chain.py", "--tenant-id", "tenant_a"])
    monkeypatch.setattr(
        verify_tenant_audit_chain,
        "verify_tenant_chain",
        lambda _tenant: (valid, [] if valid else ["row id=entry-a: entry_hash_mismatch"]),
    )

    assert verify_tenant_audit_chain.main() == status

    lines = capsys.readouterr().out.splitlines()
    if valid:
        assert lines == ["OK: tenant 'tenant_a' audit chain verified clean"]
    else:
        assert lines == ["FAILURES for tenant 'tenant_a':", "  - row id=entry-a: entry_hash_mismatch"]
