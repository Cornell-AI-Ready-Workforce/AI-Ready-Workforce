"""The Recovery Day unit one-shot under forced RLS, after the switch, on synthetic rows (L537, plan section 6)."""

import hashlib
import json
import re

import pytest
from psycopg.errors import RaiseException
from sqlalchemy import text

from scripts.apply_schema_one_shot import apply_schema_one_shot
from tests.recovery_day_sql_scope import SYNTHETIC_ONE_SHOTS, apply_scoped_one_shot, scoped_sql
from tests_tenancy_postgres import test_recovery_day_steps_switch as switch_tests
from tests_tenancy_postgres.test_recovery_day_steps_switch import (
    FAMILY,
    MOVES,
    OTHER_TENANT,
    STEPS,
    SWITCH,
    _refuses,
    _rows,
)

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

# The switch tests' seed fixture: target family, both runs and rows of other families.
seed = switch_tests.seed
UNIT = "recovery-day-unit.sql"
[LITERAL] = re.findall(r"\$unit\$(.*?)\$unit\$", (SYNTHETIC_ONE_SHOTS / UNIT).read_bytes().decode("utf-8"), re.S)
SHA = hashlib.sha256(LITERAL.encode("utf-8")).hexdigest()
GUARD_A = "guard a (family on steps_v1 with the study1 binding) refused: 0 of 1 family"
NOTICE = (
    f"schema-one-shot: NOTICE recovery-day-unit: family {FAMILY} scoring_config {{}} -> unit recovery_day_v1 "
    f"(unit_sha256 {SHA}, {len(LITERAL.encode())} bytes); sessions launched after the commit freeze the unit"
)


def _config(engine):
    with engine.connect() as connection:
        query = text("SELECT scoring_config::text FROM task_families WHERE id = :id")
        return connection.execute(query, {"id": FAMILY}).scalar_one()


def _set_config(engine, value):
    with engine.begin() as connection:
        query = text("UPDATE task_families SET scoring_config = cast(:value AS json) WHERE id = :id")
        connection.execute(query, {"value": value, "id": FAMILY})


def test_the_one_shot_writes_the_literal_bytes_after_the_switch_and_changes_nothing_else(
    seed, owner_engine, runtime_role_url, capsys
):
    seed()
    apply_scoped_one_shot(database_url=runtime_role_url, filename=SWITCH)
    before = _rows(owner_engine)
    apply_scoped_one_shot(database_url=runtime_role_url, filename=UNIT)
    after = _rows(owner_engine)
    assert _config(owner_engine) == LITERAL and SHA == "046846444113c381b19fa1f8c73f528f7719da2605d4e14118232c0ef3c169f1"
    assert before["task_families"][FAMILY].pop("scoring_config") == {}
    assert after["task_families"][FAMILY].pop("scoring_config") == json.loads(LITERAL)
    assert after == before
    assert capsys.readouterr().out.splitlines()[-1] == NOTICE


@pytest.mark.parametrize(
    ("flow", "tenant"),
    [
        (MOVES, None),
        ({**STEPS, "scoring_binding": {**STEPS["scoring_binding"], "facts_sha256": "0" * 64}}, None),
        ({key: value for key, value in STEPS.items() if key != "scoring_binding"}, None),
        (STEPS, OTHER_TENANT),
    ],
    ids=["moves", "other pins", "no binding", "other tenant"],
)
def test_guard_a_refuses_a_family_without_the_switch_binding(seed, owner_engine, runtime_role_url, flow, tenant):
    seed(flow=flow, **({"target_tenant": tenant} if tenant else {}))
    _refuses(owner_engine, runtime_role_url, UNIT, f"recovery-day-unit: {GUARD_A}")


@pytest.mark.parametrize("config", ["UNIT", '{"x": 1, "y": 2}', "[]"], ids=["second run", "other keys", "array"])
def test_guard_b_refuses_a_scoring_config_that_is_not_empty(seed, owner_engine, runtime_role_url, config):
    seed(flow=STEPS)
    _set_config(owner_engine, LITERAL if config == "UNIT" else config)
    _refuses(owner_engine, runtime_role_url, UNIT,
             "recovery-day-unit: guard b (scoring_config is {}) refused: 0 of 1 family with an empty scoring_config")


def test_guard_c_refuses_a_literal_with_another_sha(seed, owner_engine, runtime_role_url, tmp_path):
    seed(flow=STEPS)
    script = scoped_sql(UNIT)
    changed = LITERAL.replace("recovery_day_v1", "recovery_day_v9")
    (tmp_path / UNIT).write_bytes(script.replace(LITERAL, changed).encode("utf-8"))
    before = _rows(owner_engine)
    refusal = f"recovery-day-unit: guard c (unit literal sha256) refused: 0 of 1 literal with sha256 {SHA}"
    with pytest.raises(RaiseException, match=re.escape(refusal)):
        apply_schema_one_shot(database_url=runtime_role_url, filename=UNIT, one_shots_dir=tmp_path)
    assert _rows(owner_engine) == before


@pytest.fixture()
def skip_trigger(owner_engine):
    """Installs a trigger that skips each task_families update, so the update changes 0 rows."""
    def install():
        with owner_engine.begin() as connection:
            connection.execute(text("""CREATE FUNCTION s11_skip() RETURNS trigger LANGUAGE plpgsql AS $f$
                BEGIN RETURN NULL; END $f$"""))
            connection.execute(text("""CREATE TRIGGER s11_skip BEFORE UPDATE ON task_families
                FOR EACH ROW EXECUTE FUNCTION s11_skip()"""))
    yield install
    with owner_engine.begin() as connection:
        connection.execute(text("DROP TRIGGER IF EXISTS s11_skip ON task_families"))
        connection.execute(text("DROP FUNCTION IF EXISTS s11_skip()"))


def test_the_row_count_guard_refuses_when_no_family_updates(seed, owner_engine, runtime_role_url, skip_trigger):
    seed(flow=STEPS)
    skip_trigger()
    _refuses(owner_engine, runtime_role_url, UNIT,
             "recovery-day-unit: guard d (one family updated) refused: 0 of 1 family updated")

