#!/usr/bin/env python
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.owner_database_url import owner_database_url

ROOT_DIR = Path(__file__).resolve().parents[3]
API_DIR = ROOT_DIR / "apps" / "api"

REQUIRED_COLUMNS = {"tenant_id", "prev_hash", "id", "created_at"}

DUPLICATE_PREV_HASH_SQL = """
select
  tenant_id,
  prev_hash,
  count(*) as duplicate_count,
  (array_agg(id order by created_at asc, id asc))[1:5] as sample_ids
from audit_logs
group by tenant_id, prev_hash
having count(*) > 1
order by duplicate_count desc, tenant_id asc, prev_hash asc
limit :limit
"""


@dataclass(frozen=True)
class AuditPrevHashDuplicate:
    tenant_id: str
    prev_hash: str
    duplicate_count: int
    sample_ids: tuple[str, ...]


@dataclass(frozen=True)
class AuditPrevHashUniquenessStatus:
    ok: bool
    skipped: bool
    reason: str
    duplicates: tuple[AuditPrevHashDuplicate, ...] = ()


def load_local_runtime_env() -> Path | None:
    for path in (API_DIR / ".env.local", API_DIR / ".env"):
        if not path.exists():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if not key:
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            os.environ.setdefault(key, value)
        return path
    return None


def _database_url() -> str:
    url = owner_database_url() or os.getenv("AIW_DATABASE_URL")
    if not url:
        raise RuntimeError("AIW_DATABASE_OWNER_URL or AIW_DATABASE_URL must be set")
    return url


def _normalize_sample_ids(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    return (str(value),)


def _status_from_duplicates(duplicates: list[AuditPrevHashDuplicate]) -> AuditPrevHashUniquenessStatus:
    if not duplicates:
        return AuditPrevHashUniquenessStatus(ok=True, skipped=False, reason="no_duplicate_prev_hashes")
    return AuditPrevHashUniquenessStatus(
        ok=False,
        skipped=False,
        reason="duplicate_prev_hashes",
        duplicates=tuple(duplicates),
    )


def audit_prev_hash_status(
    *,
    table_exists: bool,
    available_columns: set[str],
    duplicate_rows: list[Mapping[str, Any]],
) -> AuditPrevHashUniquenessStatus:
    if not table_exists:
        return AuditPrevHashUniquenessStatus(ok=True, skipped=True, reason="audit_logs_table_missing")

    missing_columns = sorted(REQUIRED_COLUMNS - available_columns)
    if missing_columns:
        return AuditPrevHashUniquenessStatus(
            ok=True,
            skipped=True,
            reason=f"audit_logs_columns_missing:{','.join(missing_columns)}",
        )

    duplicates = [
        AuditPrevHashDuplicate(
            tenant_id=str(row["tenant_id"]),
            prev_hash=str(row["prev_hash"]),
            duplicate_count=int(row["duplicate_count"]),
            sample_ids=_normalize_sample_ids(row["sample_ids"]),
        )
        for row in duplicate_rows
    ]
    return _status_from_duplicates(duplicates)


def check_audit_prev_hash_uniqueness(database_url: str, *, limit: int = 8) -> AuditPrevHashUniquenessStatus:
    engine = create_engine(database_url, future=True, pool_pre_ping=True)
    try:
        inspector = inspect(engine)
        if not inspector.has_table("audit_logs"):
            return audit_prev_hash_status(table_exists=False, available_columns=set(), duplicate_rows=[])

        available_columns = {column["name"] for column in inspector.get_columns("audit_logs")}
        if REQUIRED_COLUMNS - available_columns:
            return audit_prev_hash_status(
                table_exists=True,
                available_columns=available_columns,
                duplicate_rows=[],
            )

        with engine.connect() as connection:
            rows = connection.execute(
                text(DUPLICATE_PREV_HASH_SQL),
                {"limit": limit},
            ).mappings().all()
    except SQLAlchemyError as exc:
        raise RuntimeError(f"could_not_check_audit_prev_hash_uniqueness:{exc.__class__.__name__}") from exc
    finally:
        engine.dispose()

    return audit_prev_hash_status(
        table_exists=True,
        available_columns=available_columns,
        duplicate_rows=rows,
    )


def format_failure(status: AuditPrevHashUniquenessStatus) -> str:
    lines = [
        "audit-prev-hash-uniqueness: FAIL reason=duplicate_prev_hashes",
        "The audit_logs table contains hash-chain forks that would block uq_audit_logs_tenant_prev_hash.",
        "This check is read-only and will not repair or reset audit data.",
    ]
    for duplicate in status.duplicates:
        sample_ids = ", ".join(duplicate.sample_ids) if duplicate.sample_ids else "(none)"
        lines.append(
            "duplicate "
            f"tenant_id={duplicate.tenant_id!r} "
            f"prev_hash={duplicate.prev_hash!r} "
            f"count={duplicate.duplicate_count} "
            f"sample_ids=[{sample_ids}]"
        )
    lines.extend(
        [
            "Manual next steps: inspect the listed tenant audit history, preserve any evidence needed,",
            "then choose an explicit local reset or repair path outside this launcher before rerunning migrations.",
        ]
    )
    return "\n".join(lines)


def main() -> int:
    load_local_runtime_env()
    try:
        status = check_audit_prev_hash_uniqueness(_database_url())
    except RuntimeError as exc:
        print(f"audit-prev-hash-uniqueness: FAIL reason={exc}", file=sys.stderr)
        return 1

    if status.ok:
        detail = f"skipped reason={status.reason}" if status.skipped else status.reason
        print(f"audit-prev-hash-uniqueness: OK {detail}")
        return 0

    print(format_failure(status), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
