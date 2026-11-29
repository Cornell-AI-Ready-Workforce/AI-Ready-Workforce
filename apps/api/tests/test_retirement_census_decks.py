"""NUL-escaped frozen JSON in the retirement census."""
from __future__ import annotations

import json

from alembic import command
import pytest
from sqlalchemy import text

from tests.rubric_backfill_fixtures import notices, plane
from tests.test_retirement_census_read import FILE, REVISION, assert_counts, base, material, session

__all__ = ["plane"]


@pytest.mark.parametrize("snapshot", [
    {"pack": {"materials": [material()]}, "private": "\x00"},
], ids=["nul-escape"])
def test_json_shapes_and_escape_guard(capsys, plane, snapshot):
    command.upgrade(plane.cfg, REVISION)
    with plane.engine.begin() as conn:
        args = base(conn)
        sid = session(*args, snapshot={})
        conn.execute(text("UPDATE sessions SET instrument_snapshot = CAST(:value AS json) WHERE id = :id"),
                     {"id": sid, "value": json.dumps(snapshot)})
        # The positive sibling proves an invalid row does not suppress other valid rows.
        session(*args)
    excluded = int(isinstance(snapshot, dict) and snapshot.get("private") == "\x00")
    assert_counts(notices(capsys, plane, FILE), **{
        "deck_sessions non-preview active": 1, "deck_material_sessions non-preview active": 1,
        "excluded_snapshot_nul": excluded})


