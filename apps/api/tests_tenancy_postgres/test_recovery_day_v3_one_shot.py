"""The v1-to-v3 cutover through the image's runner under forced RLS."""

import hashlib
import json
import re
import textwrap

import pytest
from psycopg.errors import RaiseException

from app.services.recovery_day_v3 import recovery_day_v3_pins
from scripts.apply_schema_one_shot import apply_schema_one_shot
from scripts.build_recovery_day_unit import recovery_day_unit
from tests.recovery_day_sql_scope import SYNTHETIC_ONE_SHOTS, apply_scoped_one_shot, scoped_sql
from tests_tenancy_postgres.test_recovery_day_steps_switch import (
    FAMILY, MOVES, OTHER_TENANT, STEPS, _refuses, _rows,
)
from tests_tenancy_postgres.test_recovery_day_unit_one_shot import (
    GUARD_A, _config, _set_config, seed as seed, skip_trigger as skip_trigger,
)
from tests_tenancy_postgres.test_recovery_day_unit_scoring import (
    VALIDATE, _run, tenant_rows as tenant_rows,
)

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]
FILE = "recovery-day-unit-v3.sql"
SCRIPT = (SYNTHETIC_ONE_SHOTS / FILE).read_bytes().decode()
[LITERAL] = re.findall(r"\$unit\$(.*?)\$unit\$", SCRIPT, re.S)
PREVIOUS = json.dumps(recovery_day_unit("recovery_day_v1"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
V3_REFERENCE = {**STEPS["scoring_binding"], "binding_sha256": recovery_day_v3_pins()["binding_sha256"]}


def test_swap_updates_only_the_unit_and_binding_hash_on_one_family(
    seed, owner_engine, runtime_role_url, capsys,
):
    seed(flow=STEPS)
    _set_config(owner_engine, PREVIOUS)
    before = _rows(owner_engine)
    apply_scoped_one_shot(database_url=runtime_role_url, filename=FILE)
    after = _rows(owner_engine)
    assert _config(owner_engine).encode() == LITERAL.encode()
    assert json.loads(LITERAL) == recovery_day_unit("recovery_day_v3")
    assert before["task_families"][FAMILY].pop("scoring_config") == json.loads(PREVIOUS)
    assert after["task_families"][FAMILY].pop("scoring_config") == json.loads(LITERAL)
    old_flow = before["task_families"][FAMILY].pop("flow_config")
    new_flow = after["task_families"][FAMILY].pop("flow_config")
    old_reference = old_flow.pop("scoring_binding")
    assert new_flow.pop("scoring_binding") == {
        **old_reference, "binding_sha256": recovery_day_v3_pins()["binding_sha256"]} == V3_REFERENCE
    assert old_flow == new_flow
    assert before == after
    assert capsys.readouterr().out.splitlines()[-1] == (
        f"schema-one-shot: NOTICE recovery-day-unit-v3: family {FAMILY} scoring_config recovery_day_v1 "
        f"-> unit recovery_day_v3 (unit_sha256 {hashlib.sha256(LITERAL.encode()).hexdigest()}, "
        f"{len(LITERAL.encode())} bytes; binding_sha256 {V3_REFERENCE['binding_sha256']}); "
        "sessions launched after the commit freeze the unit"
    )


@pytest.mark.parametrize("config", ["v2", "v3-with-v1-binding", "empty", "altered-v1"])
def test_guard_b_requires_the_full_v1_unit(seed, owner_engine, runtime_role_url, config):
    seed(flow=STEPS)
    values = {"v2": recovery_day_unit("recovery_day_v2"), "empty": {},
              "altered-v1": {**recovery_day_unit("recovery_day_v1"), "files": {}},
              "v3-with-v1-binding": recovery_day_unit("recovery_day_v3")}
    _set_config(owner_engine, json.dumps(values[config]))
    _refuses(owner_engine, runtime_role_url, FILE,
             "recovery-day-unit-v3: guard b (scoring_config is recovery_day_v1) refused: "
             "0 of 1 family with the generated v1 scoring_config")


@pytest.mark.parametrize("flow,tenant", [
    (MOVES, None),
    ({**STEPS, "scoring_binding": {**STEPS["scoring_binding"], "facts_sha256": "0" * 64}}, None),
    ({key: value for key, value in STEPS.items() if key != "scoring_binding"}, None),
    ({**STEPS, "scoring_binding": V3_REFERENCE}, None),
    (STEPS, OTHER_TENANT),
], ids=["moves", "other-binding", "no-binding", "v1-with-v3-binding", "other-tenant"])
def test_guard_a_refuses_without_writing(seed, owner_engine, runtime_role_url, flow, tenant):
    seed(flow=flow, **({"target_tenant": tenant} if tenant else {}))
    _set_config(owner_engine, PREVIOUS)
    _refuses(owner_engine, runtime_role_url, FILE, "recovery-day-unit-v3: " + GUARD_A)


def test_second_run_refuses_on_the_changed_reference(seed, owner_engine, runtime_role_url):
    seed(flow=STEPS)
    _set_config(owner_engine, PREVIOUS)
    apply_scoped_one_shot(database_url=runtime_role_url, filename=FILE)
    _refuses(owner_engine, runtime_role_url, FILE, "recovery-day-unit-v3: " + GUARD_A)


def test_guard_c_refuses_corrupt_literal_without_writing(seed, owner_engine, runtime_role_url, tmp_path):
    seed(flow=STEPS)
    _set_config(owner_engine, PREVIOUS)
    script = scoped_sql(FILE)
    (tmp_path / FILE).write_bytes(script.replace(LITERAL, LITERAL.replace("recovery_day_v3", "corrupt")).encode())
    before = _rows(owner_engine)
    with pytest.raises(RaiseException, match="recovery-day-unit-v3: guard c"):
        apply_schema_one_shot(database_url=runtime_role_url, filename=FILE, one_shots_dir=tmp_path)
    assert _rows(owner_engine) == before


def test_guard_d_refuses_a_skipped_update(seed, owner_engine, runtime_role_url, skip_trigger):
    seed(flow=STEPS)
    _set_config(owner_engine, PREVIOUS)
    skip_trigger()
    _refuses(owner_engine, runtime_role_url, FILE,
             "recovery-day-unit-v3: guard d (one family updated) refused: 0 of 1 family updated")


def test_validate_accepts_the_family_after_the_v3_swap(runtime_role_url, tenant_rows):
    script = VALIDATE.replace(
        "'recovery-day-steps-switch.sql', 'recovery-day-unit.sql'",
        "'recovery-day-steps-switch.sql', 'recovery-day-unit.sql', 'recovery-day-unit-v3.sql'",
    )
    assert _run(script, runtime_role_url) == {"label": "recovery_day_v3", "valid": True, "error": None}


@pytest.fixture()
def corrupt_update(owner_engine):
    def install(statement):
        with owner_engine.begin() as conn:
            conn.exec_driver_sql("CREATE FUNCTION rdv3_corrupt() RETURNS trigger LANGUAGE plpgsql AS $f$ "
                                 "BEGIN " + statement + "; RETURN NEW; END $f$")
            conn.exec_driver_sql("CREATE TRIGGER rdv3_corrupt BEFORE UPDATE ON task_families "
                                 "FOR EACH ROW EXECUTE FUNCTION rdv3_corrupt()")
    yield install
    with owner_engine.begin() as conn:
        conn.exec_driver_sql("DROP TRIGGER IF EXISTS rdv3_corrupt ON task_families")
        conn.exec_driver_sql("DROP FUNCTION IF EXISTS rdv3_corrupt()")


@pytest.mark.parametrize("statement,guard", [
    ("NEW.scoring_config := '{}'::json", "e (v3 unit and binding written)"),
    ("NEW.flow_config := (NEW.flow_config::jsonb - 'scoring_binding')::json", "e (v3 unit and binding written)"),
    ("NEW.flow_config := (NEW.flow_config::jsonb || '{\"unexpected\":true}'::jsonb)::json",
     "f (other flow keys unchanged)"),
], ids=["unit", "binding", "other-flow-key"])
def test_post_write_guards_roll_back_a_corrupt_update(
    seed, owner_engine, runtime_role_url, corrupt_update, statement, guard,
):
    seed(flow=STEPS)
    _set_config(owner_engine, PREVIOUS)
    corrupt_update(statement)
    _refuses(owner_engine, runtime_role_url, FILE, f"recovery-day-unit-v3: guard {guard} refused: 0 of 1 family")


SNAPSHOTS = VALIDATE[:VALIDATE.index("with tenant():\n    unit =")] + textwrap.dedent("""
    from aiw_scoring.engine_api import unit_sha256
    from app.repositories.runtime import session_repository
    from app.schemas.sessions import Session
    from app.services.assessment_launch_insert import insert_launch_session
    from app.services.instrument_snapshot import build_instrument_snapshot
    from app.services.steps_binding import resolve_session_binding, session_version_label
    from scripts.build_recovery_day_unit import recovery_day_unit

    def launch():
        family = case_repository.get_task_family(UUID(FAMILY))
        snapshot = build_instrument_snapshot(family, tenant_id=TENANT, session_policy={})
        session = Session(tenant_id=TENANT, task_family_id=family.id, candidate_id='synthetic-v3',
                          status='active', policy={}, instrument_snapshot=snapshot,
                          simulation_spec_id=str(snapshot['simulation_spec']['id']),
                          simulation_spec_version=str(snapshot['simulation_spec']['version']))
        return insert_launch_session(session)

    with tenant():
        before = launch()
        original = session_repository.get_session(before.id).instrument_snapshot
    apply_scoped_one_shot(database_url=URL, filename='recovery-day-unit-v3.sql')
    with tenant():
        after = launch()
        old_snapshot = session_repository.get_session(before.id).instrument_snapshot
        new_snapshot = session_repository.get_session(after.id).instrument_snapshot
    assert old_snapshot == original
    labels, references = [], []
    for snapshot, label in ((old_snapshot, 'recovery_day_v1'), (new_snapshot, 'recovery_day_v3')):
        resolved = resolve_session_binding(snapshot)
        assert snapshot['scoring_unit']['unit_sha256'] == unit_sha256(recovery_day_unit(label))
        assert {key: value for key, value in snapshot['scoring_unit'].items() if key != 'unit_sha256'} == recovery_day_unit(label)
        reference = snapshot['flow_config']['scoring_binding']
        assert reference == {'id': resolved.binding_id, 'binding_sha256': resolved.binding_sha256,
                             'facts_sha256': resolved.facts_sha256}
        labels.append(session_version_label(snapshot))
        references.append(reference)
    assert labels == ['recovery_day_v1', 'recovery_day_v3']
    print(json.dumps({'labels': labels, 'references': references, 'old_snapshot_unchanged': True}))
""")


def test_pre_swap_session_keeps_v1_and_post_swap_launch_freezes_v3(runtime_role_url, tenant_rows):
    assert _run(SNAPSHOTS, runtime_role_url) == {
        "labels": ["recovery_day_v1", "recovery_day_v3"],
        "references": [STEPS["scoring_binding"], V3_REFERENCE], "old_snapshot_unchanged": True,
    }
