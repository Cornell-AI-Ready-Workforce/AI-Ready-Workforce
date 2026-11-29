"""Use the reviewed one-shot SQL against synthetic rows without copying live IDs."""

import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.apply_schema_one_shot import ONE_SHOTS_DIR, apply_schema_one_shot

TENANT = "org_example-scoring"
FAMILY = "11111111-1111-4111-8111-111111111111"
RUNS = ("22222222-2222-4222-8222-222222222222", "33333333-3333-4333-8333-333333333333")
SYNTHETIC_ONE_SHOTS = Path(__file__).parent / "fixtures" / "reviewed_one_shots"
SYNTHETIC_FILENAMES = frozenset({
    "recovery-day-steps-switch.sql",
    "recovery-day-unit.sql",
    "recovery-day-unit-v2.sql",
    "recovery-day-unit-v3.sql",
    "recovery-day-open-pairs-read.sql",
    "score-switch-census-read.sql",
})


def one_shot_test_path(filename: str) -> Path:
    directory = SYNTHETIC_ONE_SHOTS if filename in SYNTHETIC_FILENAMES else ONE_SHOTS_DIR
    return directory / filename


def scoped_sql(filename: str, *, tenant: str = TENANT, family: str = FAMILY) -> str:
    sql = (SYNTHETIC_ONE_SHOTS / filename).read_text(encoding="utf-8")
    tenant_match = re.search(r"^\s*(?:SET LOCAL app\.current_tenant_id =|tenant (?:constant )?text :=) ('[^']+');", sql, re.M)
    family_match = re.search(r"^\s*(?:target_family CONSTANT|family (?:constant )?)\s*text := ('[^']+');", sql, re.M)
    assert tenant_match and family_match, f"{filename} must explicitly scope its tenant and family"
    sql = sql.replace(tenant_match[1], f"'{tenant}'").replace(family_match[1], f"'{family}'")
    if filename == "recovery-day-steps-switch.sql":
        run_array = re.search(r"target_runs CONSTANT text\[\] := ARRAY\[(.*?)\];", sql, re.S)
        assert run_array, f"{filename} must declare the two target runs"
        for old, new in zip(re.findall(r"'[^']+'", run_array[1]), RUNS, strict=True):
            sql = sql.replace(old, f"'{new}'")
    return sql


@contextmanager
def scoped_one_shot_dir(filename: str) -> Iterator[Path]:
    with TemporaryDirectory() as scratch:
        directory = Path(scratch)
        (directory / filename).write_text(scoped_sql(filename), encoding="utf-8")
        yield directory


def apply_scoped_one_shot(*, database_url: str, filename: str) -> None:
    with scoped_one_shot_dir(filename) as one_shots_dir:
        apply_schema_one_shot(database_url=database_url, filename=filename, one_shots_dir=one_shots_dir)
