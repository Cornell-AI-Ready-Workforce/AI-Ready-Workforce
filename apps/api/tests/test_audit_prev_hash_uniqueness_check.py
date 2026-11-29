import re

from scripts.check_audit_prev_hash_uniqueness import (
    DUPLICATE_PREV_HASH_SQL,
    REQUIRED_COLUMNS,
    audit_prev_hash_status,
    format_failure,
)


def test_clean_audit_prev_hash_status_passes() -> None:
    status = audit_prev_hash_status(
        table_exists=True,
        available_columns=set(REQUIRED_COLUMNS),
        duplicate_rows=[],
    )

    assert status.ok is True
    assert status.skipped is False
    assert status.reason == "no_duplicate_prev_hashes"
    assert status.duplicates == ()


def test_duplicate_audit_prev_hash_status_fails_with_samples() -> None:
    status = audit_prev_hash_status(
        table_exists=True,
        available_columns=set(REQUIRED_COLUMNS),
        duplicate_rows=[
            {
                "tenant_id": "tenant_a",
                "prev_hash": "forked-hash",
                "duplicate_count": 2,
                "sample_ids": ["row_1", "row_2"],
            }
        ],
    )

    assert status.ok is False
    assert status.reason == "duplicate_prev_hashes"

    output = format_failure(status)
    assert "tenant_id='tenant_a'" in output
    assert "prev_hash='forked-hash'" in output
    assert "count=2" in output
    assert "sample_ids=[row_1, row_2]" in output
    assert "read-only" in output
    assert "will not repair or reset audit data" in output


def test_audit_prev_hash_status_skips_before_audit_table_exists() -> None:
    status = audit_prev_hash_status(
        table_exists=False,
        available_columns=set(),
        duplicate_rows=[],
    )

    assert status.ok is True
    assert status.skipped is True
    assert status.reason == "audit_logs_table_missing"


def test_audit_prev_hash_status_skips_before_required_columns_exist() -> None:
    status = audit_prev_hash_status(
        table_exists=True,
        available_columns={"tenant_id"},
        duplicate_rows=[],
    )

    assert status.ok is True
    assert status.skipped is True
    assert status.reason.startswith("audit_logs_columns_missing:")
    assert "prev_hash" in status.reason


def test_duplicate_audit_prev_hash_query_is_read_only() -> None:
    forbidden_verbs = {"alter", "create", "delete", "drop", "insert", "truncate", "update"}
    found = set(re.findall(r"\b[a-z]+\b", DUPLICATE_PREV_HASH_SQL.lower()))

    assert "select" in found
    assert "audit_logs" in DUPLICATE_PREV_HASH_SQL
    assert found.isdisjoint(forbidden_verbs)
