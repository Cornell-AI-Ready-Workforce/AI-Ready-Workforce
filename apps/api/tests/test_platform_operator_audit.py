from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import select

from app.core.platform_operator_audit_hash import (
    compute_platform_operator_audit_hash,
)
from app.db.session import SessionLocal
from app.models.events import AuditLogModel, PlatformOperatorAuditLogModel
from app.models.tenancy_classification import MODEL_TENANCY, TenancyKind


def _operator_rows():
    from app.models.events import PlatformOperatorAuditLogModel

    with SessionLocal() as db:
        return (
            db.execute(
                select(PlatformOperatorAuditLogModel).order_by(
                    PlatformOperatorAuditLogModel.created_at.asc(),
                    PlatformOperatorAuditLogModel.id.asc(),
                )
            )
            .scalars()
            .all()
        )


def test_operator_mint_writes_separate_global_ledger(client) -> None:
    response = client.post(
        "/v1/auth/operator-token",
        headers={
            "X-Request-Id": "request-mint-1",
        },
        json={
            "email": "operator@cornell.edu",
            "password": "operator-password-test",
        },
    )
    assert response.status_code == 201, response.text

    rows = _operator_rows()
    assert len(rows) == 1
    assert rows[0].actor_subject == "operator@cornell.edu"
    assert rows[0].action == "operator_token_mint"
    assert rows[0].outcome == "success"
    assert rows[0].target_tenant_id is None
    assert rows[0].request_id == "request-mint-1"
    assert rows[0].prev_hash == "GENESIS"
    assert len(rows[0].entry_hash) == 64

    with SessionLocal() as db:
        assert db.execute(select(AuditLogModel)).scalars().all() == []


def test_unauthorized_operator_mint_is_audited(client) -> None:
    response = client.post(
        "/v1/auth/operator-token",
        headers={
            "X-Request-Id": "request-mint-denied",
        },
        json={
            "email": "not-allowlisted@cornell.edu",
            "password": "operator-password-test",
        },
    )
    assert response.status_code == 401

    rows = _operator_rows()
    assert len(rows) == 1
    assert rows[0].actor_subject == "unauthenticated"
    assert rows[0].action == "operator_token_mint"
    assert rows[0].outcome == "denied"
    assert rows[0].request_id != "request-mint-denied"
    UUID(rows[0].request_id)


def test_unauthenticated_operator_mint_audit_uses_server_owned_identity_and_request_id(
    client,
) -> None:
    response = client.post(
        "/v1/auth/operator-token",
        headers={
            "X-Request-Id": "attacker-controlled-request-id",
        },
        json={
            "email": "attacker-controlled@cornell.edu",
            "password": "wrong-password",
        },
    )
    assert response.status_code == 401

    rows = _operator_rows()
    assert len(rows) == 1
    assert rows[0].actor_subject == "unauthenticated"
    assert rows[0].actor_subject != "attacker-controlled@cornell.edu"
    assert rows[0].request_id != "attacker-controlled-request-id"
    UUID(rows[0].request_id)


def test_verified_operator_analytics_access_is_audited(
    client,
    operator_headers,
) -> None:
    response = client.get(
        "/v1/analytics/ai-use-summary",
        headers={**operator_headers, "X-Request-Id": "request-analytics-1"},
    )
    assert response.status_code == 200, response.text

    rows = _operator_rows()
    assert [row.action for row in rows] == [
        "operator_token_mint",
        "analytics_ai_use_summary_read",
    ]
    assert rows[-1].outcome == "success"
    assert rows[-1].request_id == "request-analytics-1"
    assert rows[-1].target_tenant_id is None


def test_operator_hash_chain_verification_detects_tampering(
    client,
    operator_headers,
) -> None:
    from app.models.events import PlatformOperatorAuditLogModel
    from app.db.platform_operator_audit import (
        list_platform_operator_audit_entries,
        verify_platform_operator_audit_chain,
    )

    response = client.get(
        "/v1/analytics/score-completions",
        headers=operator_headers,
    )
    assert response.status_code == 200, response.text

    valid = verify_platform_operator_audit_chain(
        list_platform_operator_audit_entries()
    )
    assert valid.valid is True
    assert valid.checked_entries == 2

    with SessionLocal() as db:
        row = db.execute(
            select(PlatformOperatorAuditLogModel).where(
                PlatformOperatorAuditLogModel.action
                == "analytics_score_completions_read"
            )
        ).scalar_one()
        row.outcome = "denied"
        db.commit()

    invalid = verify_platform_operator_audit_chain(
        list_platform_operator_audit_entries()
    )
    assert invalid.valid is False
    assert invalid.error_code == "operator_audit_chain_invalid"
    assert invalid.error_detail == "entry_hash_mismatch"


def test_operator_append_follows_chain_tip_when_timestamps_are_out_of_order(
    client,
) -> None:
    from app.db.platform_operator_audit import (
        append_platform_operator_audit,
        list_platform_operator_audit_entries,
        verify_platform_operator_audit_chain,
    )

    later = datetime.now(timezone.utc)
    earlier = later - timedelta(seconds=1)
    first_hash = compute_platform_operator_audit_hash(
        prev_hash="GENESIS",
        entry_id="first",
        actor_subject="operator_1",
        action="first",
        outcome="success",
        target_tenant_id=None,
        request_id="request-first",
        created_at=later,
    )
    second_hash = compute_platform_operator_audit_hash(
        prev_hash=first_hash,
        entry_id="second",
        actor_subject="operator_1",
        action="second",
        outcome="success",
        target_tenant_id=None,
        request_id="request-second",
        created_at=earlier,
    )
    with SessionLocal() as db:
        db.add_all(
            [
                PlatformOperatorAuditLogModel(
                    id="first",
                    actor_subject="operator_1",
                    action="first",
                    outcome="success",
                    request_id="request-first",
                    created_at=later,
                    prev_hash="GENESIS",
                    entry_hash=first_hash,
                ),
                PlatformOperatorAuditLogModel(
                    id="second",
                    actor_subject="operator_1",
                    action="second",
                    outcome="success",
                    request_id="request-second",
                    created_at=earlier,
                    prev_hash=first_hash,
                    entry_hash=second_hash,
                ),
            ]
        )
        db.commit()

    append_platform_operator_audit(
        actor_subject="operator_1",
        action="third",
        outcome="success",
        request_id="request-third",
    )

    entries = list_platform_operator_audit_entries()
    assert len(entries) == 3
    assert verify_platform_operator_audit_chain(entries).valid is True


def test_idempotent_operator_audit_serializes_concurrent_retries(client) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from app.db.platform_operator_audit import (
        append_operator_audit_in_session,
        list_platform_operator_audit_entries,
        verify_platform_operator_audit_chain,
    )

    def append(job_id):
        with SessionLocal.begin() as db:
            append_operator_audit_in_session(
                db, actor_subject="operator_1", action="operator_assessment_run_research_raw_export",
                outcome="success", target_tenant_id="tenant_a", request_id=job_id, deduplicate=True,
            )

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(append, ["job-one", "job-two"] * 4))
    entries = list_platform_operator_audit_entries()
    assert len(entries) == 2
    assert {row["request_id"] for row in entries} == {"job-one", "job-two"}
    assert verify_platform_operator_audit_chain(entries).valid is True


def test_operator_ledger_model_is_global_shared() -> None:
    assert (
        MODEL_TENANCY["PlatformOperatorAuditLogModel"]
        is TenancyKind.GLOBAL_SHARED
    )


@pytest.mark.parametrize(("target_tenant_id", "legacy_digest"), [
    (None, "9ac48f91761ddfdb829f6f459cd9a6c62dcdf5f90b7d93566d026e4e1deebea6"),
    ("org_1", "4644996931535f88e460d6277b2e07adc7cfb9a4653f863c8900b223b417f9b4"),
])
def test_operator_hash_without_api_key_keeps_the_legacy_digest(target_tenant_id, legacy_digest) -> None:
    # Digests from the hash function before it recorded api_key_id.
    fields = dict(
        prev_hash="GENESIS", entry_id="entry-1", actor_subject="operator@cornell.edu",
        action="operator_session_read", outcome="success", target_tenant_id=target_tenant_id,
        request_id="request-1", created_at=datetime(2026, 11, 2, 12, 0, tzinfo=timezone.utc),
    )

    assert compute_platform_operator_audit_hash(**fields) == legacy_digest
    assert compute_platform_operator_audit_hash(**fields, api_key_id=None) == legacy_digest
    assert compute_platform_operator_audit_hash(**fields, api_key_id=str(UUID(int=1))) != legacy_digest


def test_operator_chain_mixes_legacy_and_key_rows_and_detects_key_id_changes(client) -> None:
    from app.db.platform_operator_audit import (
        append_platform_operator_audit,
        list_platform_operator_audit_entries,
        verify_platform_operator_audit_chain,
    )

    key_id, other_id = str(UUID(int=1)), str(UUID(int=2))
    for action, api_key_id in (("legacy", None), ("keyed", key_id), ("legacy_again", None)):
        append_platform_operator_audit(actor_subject="operator_1", action=action, outcome="success", api_key_id=api_key_id)
    entries = list_platform_operator_audit_entries()

    assert [row["api_key_id"] for row in entries] == [None, key_id, None]
    assert verify_platform_operator_audit_chain(entries).valid is True
    for index, changed in ((1, None), (1, other_id), (0, key_id)):
        tampered = [dict(row) for row in entries]
        tampered[index]["api_key_id"] = changed
        result = verify_platform_operator_audit_chain(tampered)
        assert (result.valid, result.error_detail, result.failed_index) == (False, "entry_hash_mismatch", index)
