"""A session launched after the Recovery Day unit one-shot scores as a session without the unit (L537, plan section 6).

The synthetic family starts on moves_v1 with two attempts and both open runs. The switch and then the unit
one-shot run on it under the runtime role, and the data-pack validate endpoint then accepts the stored unit.
The launch fence refuses a session without the unit before the unit one-shot (scoring_unit_required). A session
stored as a launch before that rule stored it, and a session launched after the unit one-shot, score through the
live score job on fake model transports. Synthetic data only.
"""

import json
import os
import re
import subprocess
import sys
import textwrap

import pytest
from sqlalchemy import text

from tests.recovery_day_sql_scope import TENANT, scoped_sql

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

SCRIPT = textwrap.dedent("""
    import hashlib, json, os
    from datetime import datetime, timedelta, timezone
    from uuid import UUID, uuid4
    from fastapi import HTTPException
    from sqlalchemy import text
    from app.core.config import get_settings
    from app.api.v1.endpoints.task_families import validate_task_family_data_pack
    from app.core.security import UserContext
    from app.db.session import SessionLocal
    from app.models.events import EventLogModel
    from app.models.jobs import JobRunModel
    from app.repositories.runtime import case_repository, scoring_repository, session_repository, source_pack_repository
    from app.schemas.sessions import Session
    from app.schemas.task_families import TaskFamily
    from app.services import assessment_launch_insert, jobs, score_job, steps_binding, steps_scoring
    from app.services.instrument_snapshot import build_instrument_snapshot
    from app.services.org_directory import ensure_organization
    from helpers import create_two_attempt_candidate_workspace_family, ensure_job_run
    from tests.recovery_day_sql_scope import apply_scoped_one_shot
    from test_aiw_scoring_package import StubTransport
    from test_steps_records import BRIEF, _participant, _workspace
    from test_steps_score_job import FLOW, GIT_SHA, Gateway, _sources, card_answer
    from tests_tenancy_postgres.recovery_day_family import (FAMILY, RUNS, TENANT, put_on_moves, tenant, v3_materials,
                                                            v3_sources)

    POLICY = {'cowork_brief': BRIEF, 'raw_content_opt_in': True, 'feedback_condition': 'ai_feedback',
              'improvement_bonus': True}
    URL = os.environ['AIW_DATABASE_URL']
    get_settings().git_sha = GIT_SHA
    answers = {'steps_judge': StubTransport().send, 'steps_cards': card_answer}
    steps_scoring.open_steps_transport = lambda *, context: Gateway(answers[context.purpose])


    class InTenant:
        # The apps/api/tests seeders write tenant_a rows; this adds the same rows in the target tenant. A live
        # stream holds positions 1..n, the seeder writes 0..6 and 600, and event_logs takes no update.
        def __init__(self, db):
            self.db, self.position = db, 0

        def add(self, row):
            row.tenant_id = TENANT
            if isinstance(row, EventLogModel):
                self.position += 1
                row.stream_position = self.position
            self.db.add(row)

        def flush(self):
            self.db.flush()


    def family_on_moves():
        # Synthetic family with the v3 sources (recovery_day_family.py) and the plan and email slots with the roles
        # that FLOW names: the score job fixtures write those slots.
        names = {'action_plan': 'plan', 'stakeholder_note': 'email'}
        with tenant():
            base = create_two_attempt_candidate_workspace_family(tenant_id=TENANT)
            for task, attempt in enumerate(base.flow_config.attempts, start=1):
                pack = source_pack_repository.get_pack(UUID(str(attempt.source_pack_id)))
                source_pack_repository.save_pack(pack.model_copy(update={'materials': [
                    material.model_copy(update={'metadata': {**material.metadata, 'deliverable': names[slot]}})
                    if (slot := material.metadata.get('deliverable')) else material for material in pack.materials
                ] + v3_materials(task, v3_sources(task))}))
            put_on_moves(TaskFamily.model_validate({
                **base.model_dump(mode='json'), 'id': FAMILY,
                'variants': [{**variant.model_dump(mode='json'), 'deliverables': ['plan', 'email']}
                             for variant in base.variants],
                'flow_config': {**base.flow_config.model_dump(mode='json'), **FLOW}}))


    def launch(before_rule=False):
        with tenant():
            family = case_repository.get_task_family(UUID(FAMILY))
            snapshot = build_instrument_snapshot(family, tenant_id=TENANT, session_policy=POLICY)
            session = Session(tenant_id=TENANT, task_family_id=family.id, candidate_id='synthetic-steps',
                              status='submitted', policy=POLICY, instrument_snapshot=snapshot,
                              simulation_spec_id=str(snapshot['simulation_spec']['id']),
                              simulation_spec_version=str(snapshot['simulation_spec']['version']))
            if before_rule:
                # A session launched before the scoring unit rule froze no unit; save_session stores it as such.
                session_repository.save_session(session)
            else:
                assessment_launch_insert.insert_launch_session(session)
            sid = str(session.id)
            with SessionLocal.begin() as db:
                _participant(db, RUNS[0], FAMILY, sid, str(uuid4()), 1, tenant_id=TENANT)
                _workspace(InTenant(db), sid, 'Draft the plan for the offsite.', 'Book the hall.')
                _sources(InTenant(db), sid, 1)
        return session


    def refusal():
        try:
            launch()
        except HTTPException as exc:
            return exc.detail
        return None


    def score(session):
        with tenant():
            job_id = ensure_job_run(uuid4(), tenant_id=TENANT, attempt_count=1, session_id=session.id)
            with SessionLocal() as db:
                job = db.get(JobRunModel, job_id)
                job.request_payload = {'session_id': str(session.id)}
                job.lease_owner = 'unit-scoring-test'
                job.lease_expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
                db.commit()
                db.refresh(job)
                db.expunge(job)
        jobs._execute_job_with_principal(job, executor=score_job._handle_score_session)
        with tenant():
            return scoring_repository.get_report(session.id).score_result


    def stored_config():
        with tenant(), SessionLocal() as db:
            return db.execute(text('SELECT scoring_config::text FROM task_families WHERE id = :id'),
                              {'id': FAMILY}).scalar_one()


    ensure_organization(TENANT)
    family_on_moves()
    apply_scoped_one_shot(database_url=URL, filename='recovery-day-steps-switch.sql')
    refused = [refusal()]
    without = launch(before_rule=True)
    apply_scoped_one_shot(database_url=URL, filename='recovery-day-unit.sql')
    stored = stored_config()
    # The validate endpoint runs activation's data-pack check: step 5's unit checks on the stored literal.
    with tenant():
        report = validate_task_family_data_pack(UUID(FAMILY), user=UserContext('admin', 's11', TENANT, TENANT))
    unit = launch()
    assert 'scoring_unit' not in without.instrument_snapshot
    frozen = unit.instrument_snapshot['scoring_unit']
    assert without.instrument_snapshot['flow_config'] == unit.instrument_snapshot['flow_config']
    # steps_binding caches each unit it compiles: only the unit session reaches the unit path.
    assert not steps_binding._UNITS
    records = [score(without).session_record]
    assert not steps_binding._UNITS
    records.append(score(unit).session_record)
    assert list(steps_binding._UNITS) == [frozen['unit_sha256']]
    # dimension_order follows a hash of the session id. The packet text holds the id and that order, and the
    # entry covers both. test_unit_one_shot_parity.py compares those for one session on both paths.
    bound = {'dimension_order', 'packet_sha256', 'entry_sha256'}
    same = [record.model_dump(mode='json', exclude=bound) for record in records]
    assert same[0] == same[1], sorted(key for key in same[0] if same[0][key] != same[1][key])
    assert same[0]['version_label'] == 'recovery_day_v1'

    # An app save keeps the unit text (an older image writes {}).
    with tenant():
        case_repository.save_task_family(case_repository.get_task_family(UUID(FAMILY)))
    resaved = stored_config()
    print(json.dumps({
        'unit_sha256': frozen['unit_sha256'], 'stored_sha256': hashlib.sha256(stored.encode()).hexdigest(),
        'resaved_is_stored': resaved == stored, 'refused': refused,
        'dimensions': len(records[0].dimensions), 'validate': [report.valid, report.error],
    }))
""")


def _post_check_statements():
    """The read-only post-check in the recovery-day-unit.sql header, one statement per item."""
    header = scoped_sql("recovery-day-unit.sql")
    block = re.search(r"^--   BEGIN READ ONLY;\n(.*?)^--   COMMIT;\n", header, re.S | re.M).group(1)
    body = "\n".join(line.removeprefix("--   ") for line in block.splitlines())
    return [statement.strip() for statement in body.split(";") if statement.strip()]


@pytest.fixture()
def tenant_rows(owner_engine):
    """Remove every row of the target tenant afterwards; the switch tests seed the same family id."""
    yield
    with owner_engine.connect() as connection:
        columns = connection.execute(text(
            "SELECT c.table_name, c.column_name FROM information_schema.columns c "
            "JOIN information_schema.tables t ON t.table_schema = c.table_schema AND t.table_name = c.table_name "
            "WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE' "
            "AND c.column_name IN ('tenant_id', 'organization_id', 'owner_tenant_id')"
        )).all()
    pending = [*columns, ("organizations", "id")]
    # Foreign keys decide the order; each pass deletes the tables whose children are gone.
    for _ in range(len(columns)):
        failed = []
        for table, column in pending:
            try:
                with owner_engine.begin() as connection:
                    connection.execute(text(f'DELETE FROM public."{table}" WHERE "{column}" = :tenant'), {"tenant": TENANT})
            except Exception:
                failed.append((table, column))
        if not failed:
            return
        pending = failed
    raise AssertionError(f"rows of the target tenant remain in {sorted(table for table, _ in pending)}")


def _run(script, runtime_role_url):
    """Run the script as the runtime role; return the JSON of its last output line."""
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_DATABASE_OWNER_URL": "",
        "AIW_SKIP_STARTUP_PROBE": "false",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_MODEL_PROVIDER": "smoke",
        "LITELLM_MODE": "PRODUCTION",
        "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests")),
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_a_session_launched_after_the_unit_one_shot_scores_as_one_without_the_unit(
    runtime_role_url, runtime_engine, tenant_rows
):
    summary = _run(SCRIPT, runtime_role_url)
    sha = "046846444113c381b19fa1f8c73f528f7719da2605d4e14118232c0ef3c169f1"
    assert summary == {
        "unit_sha256": sha, "stored_sha256": sha, "resaved_is_stored": True,
        "refused": ["scoring_unit_required"], "dimensions": 4, "validate": [True, None],
    }
    with runtime_engine.connect() as connection, connection.begin():
        *setup, query = _post_check_statements()
        for statement in setup:
            connection.exec_driver_sql(statement)
        rows = connection.exec_driver_sql(query).mappings().all()
    assert [dict(row) for row in rows] == [
        {"unit_scores": 1, "label_before": "recovery_day_v1", "label_after": "recovery_day_v1", "pins_equal": True}
    ]


# The runbook's validate step on the v3 form of the family: its output slots, artifact refs and flow labels.
VALIDATE = textwrap.dedent("""
    import json, os
    from uuid import UUID
    from app.api.v1.endpoints.task_families import validate_task_family_data_pack
    from app.core.security import UserContext
    from app.repositories.runtime import case_repository
    from app.services.org_directory import ensure_organization
    from tests.recovery_day_sql_scope import apply_scoped_one_shot
    from tests_tenancy_postgres.recovery_day_family import FAMILY, TENANT, put_on_moves, tenant, v3_family

    URL = os.environ['AIW_DATABASE_URL']
    ensure_organization(TENANT)
    with tenant():
        put_on_moves(v3_family())
    for name in ('recovery-day-steps-switch.sql', 'recovery-day-unit.sql'):
        apply_scoped_one_shot(database_url=URL, filename=name)
    with tenant():
        unit = case_repository.get_task_family(UUID(FAMILY)).scoring_unit
        report = validate_task_family_data_pack(UUID(FAMILY), user=UserContext('admin', 's11', TENANT, TENANT))
    print(json.dumps({'label': unit and unit.version_label, 'valid': report.valid, 'error': report.error}))
""")


def test_the_validate_step_accepts_the_unit_on_the_v3_family(runtime_role_url, tenant_rows):
    assert _run(VALIDATE, runtime_role_url) == {"label": "recovery_day_v1", "valid": True, "error": None}
