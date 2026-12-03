"""The release file has a read-only shell and guarded output fields."""

import re

from alembic import command

from rubric_backfill_fixtures import notices, plane as plane
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR

FILE = "unit-pin-census-read.sql"
HEAD = "20261202_0001_query_indexes"


def test_unit_pin_census_has_no_writes_and_masks_printable_fields():
    sql = (ONE_SHOTS_DIR / FILE).read_text()
    code = "\n".join(line.split("--", 1)[0] for line in sql.splitlines())
    assert code.count("BEGIN;") == 1
    assert "SET TRANSACTION READ ONLY, ISOLATION LEVEL REPEATABLE READ;" in code
    assert code.rstrip().endswith("ROLLBACK;")
    assert "SET LOCAL statement_timeout = '300s';" in code
    assert "SET LOCAL lock_timeout = '5s';" in code
    assert not re.search(
        r"\b(INSERT|UPDATE|DELETE|MERGE|TRUNCATE|CREATE|ALTER|DROP|GRANT|REVOKE|LOCK|COPY|COMMIT|"
        r"VACUUM|ANALYZE|REINDEX|CLUSTER|REFRESH|NOTIFY|SECURITY|NEXTVAL|SETVAL)\b",
        code,
        re.I,
    )
    patterns = set(re.findall(r"'(\^\[[^']+\$)'", code))
    assert {
        "^[a-z][a-z0-9_]*_v[1-9][0-9]*$",
        "^[0-9a-f]{64}$",
        "^[A-Za-z0-9][A-Za-z0-9_-]{0,99}$",
        "^[A-Za-z0-9][A-Za-z0-9_-]{0,35}$",
        r"^[a-z0-9][a-z0-9._-]{0,91}\.(?:json|txt)$",
    } <= patterns
    assert "SQLERRM" not in code


def test_unit_pin_census_runs_the_complete_file_at_head(capsys, plane):
    command.upgrade(plane.cfg, HEAD)
    lines = notices(capsys, plane, FILE)
    assert len(lines) == 7
    assert re.fullmatch(r"unit-pin-census: tenants n=[0-9]+", lines[0])
    assert all(re.fullmatch(r"unit-pin-census: coverage table=\w+ counted=0 estimate=(unknown|\d+)", line)
               for line in lines[1:])
