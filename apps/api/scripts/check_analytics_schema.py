"""Phase 2B.4 analytics schema gate.

Walks every ``analytics_*`` table in the SQLAlchemy registry and fails
if any column name matches a banned identity or content substring. The
analytics outbox is pseudonymous rather than anonymous: this static schema
check prevents a future edit from adding direct identity or content columns.
"""

from __future__ import annotations

import sys

from app.db.base import Base
import app.models  # noqa: F401  (register every table before scanning)


_BANNED_SUBSTRINGS: tuple[str, ...] = (
    "email",
    "raw",
    "response",
    "answer",
    "submission",
    "transcript",
    "text",
    "note",
    "candidate_id",
    "user_id",
    "tenant_id",
    "prompt",
    "feedback",
    "address",
)


_ALLOWLIST_COLUMNS: frozenset[tuple[str, str]] = frozenset()


def main() -> int:
    violations: list[tuple[str, str, str]] = []
    for mapper in Base.registry.mappers:
        table_name: str = mapper.local_table.name
        if not table_name.startswith("analytics_"):
            continue
        for column in mapper.local_table.columns:
            col_name = column.name
            lowered = col_name.lower()
            for banned in _BANNED_SUBSTRINGS:
                if banned in lowered and (table_name, col_name) not in _ALLOWLIST_COLUMNS:
                    violations.append((table_name, col_name, banned))
    if violations:
        print("Analytics schema gate FAILED — banned column names detected:")
        for table, column, banned in violations:
            print(f"  {table}.{column} matches banned substring {banned!r}")
        return 1

    analytics_tables = sorted(
        m.local_table.name
        for m in Base.registry.mappers
        if m.local_table.name.startswith("analytics_")
    )
    if not analytics_tables:
        print("Analytics schema gate FAILED — no analytics_* tables registered")
        return 1
    print(f"Analytics schema gate OK ({len(analytics_tables)} tables scanned)")
    for name in analytics_tables:
        print(f"  - {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
