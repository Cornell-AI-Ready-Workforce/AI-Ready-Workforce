from __future__ import annotations

import pytest

from scripts.assert_fresh_database import assert_no_user_tables


def test_fresh_database_assertion_accepts_no_user_tables() -> None:
    assert_no_user_tables([])


def test_fresh_database_assertion_rejects_any_existing_user_table() -> None:
    with pytest.raises(
        RuntimeError,
        match=r"fresh_database_required: existing user tables: public\.alembic_version",
    ):
        assert_no_user_tables([("public", "alembic_version")])
