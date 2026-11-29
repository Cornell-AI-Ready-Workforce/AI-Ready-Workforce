"""The open-runs draft 13 switch one-shot under forced RLS, on synthetic rows (wiring S13)."""

import json
import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from aiw_scoring.binding_resolution import shipped_pins
from psycopg.errors import RaiseException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.assessments import AssessmentParticipantModel, AssessmentRunModel
from app.schemas.task_families import TaskFamilyFlowConfig
from tests.recovery_day_sql_scope import FAMILY, RUNS, TENANT, apply_scoped_one_shot
from tests_tenancy_postgres.session_rows import insert_session


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

OTHER_TENANT = "org_s13_other"
SIBLING, OTHER = str(uuid4()), str(uuid4())
CLOSED_RUN, SIBLING_RUN, OTHER_RUN = str(uuid4()), str(uuid4()), str(uuid4())
SWITCH, NAME = "recovery-day-steps-switch.sql", "recovery-day-steps-switch"
MOVES = {
    "scoring_protocol": "moves_v1",
    "primary_source_label": "request email",
    "material_formats": "as_authored",
    "coaching_topics": ["scope"],
}
LEGACY = {key: value for key, value in MOVES.items() if key != "scoring_protocol"}
STEPS = {**MOVES, "scoring_protocol": "steps_v1", "scoring_binding": shipped_pins("study1")}
TABLES = ("case_specs", "task_families", "assessment_runs", "assessment_participants", "sessions")
GUARD_C = "guard c (no session active in the last 24 hours and not yet scored or expired) refused"
LEFT = "left {} open sessions with no activity in 24 hours as they are ({} active, {} submitted, 0 other)"


def _family(connection, tenant, family_id, flow):
    case_id, now = str(uuid4()), datetime.now(timezone.utc)
    connection.execute(
        text("""INSERT INTO case_specs (
        id, tenant_id, title, scenario, artifacts, metrics, allowed_tools, simulator_block_ids,
        simulator_tool_ids, status, version, assessment_format, datasets, parts, blueprint_summary,
        blueprint_validation, created_at, updated_at
    ) VALUES (:case_id, :tenant, 'Synthetic case', 'Scenario', '[]'::json, '[]'::json, '[]'::json,
        '[]'::json, '[]'::json, 'published', 'v1', 'analysis_simulation', '[]'::json, '[]'::json,
        '{}'::json, '{}'::json, :now, :now)"""),
        {"case_id": case_id, "tenant": tenant, "now": now},
    )
    connection.execute(
        text("""INSERT INTO task_families (
        id, tenant_id, case_id, variants, rubric_id, status, template_lifecycle_status, version,
        generation_diagnostics, scoring_config, validity_review, governance_policy, flow_config
    ) VALUES (:family_id, :tenant, :case_id, '[]'::json, 'rubric', 'published', 'active', 3,
        '{}'::json, '{}'::json, '{}'::json, '{}'::json, cast(:flow AS json))"""),
        {"family_id": family_id, "tenant": tenant, "case_id": case_id, "flow": json.dumps(flow)},
    )


def _session(connection, family, tenant, status, *, preview=False, created=None):
    session_id = str(uuid4())
    insert_session(
        connection,
        session_id=session_id,
        tenant_id=tenant,
        task_family_id=family,
        case_id="synthetic-case",
        now=created or datetime.now(timezone.utc),
        status=status,
    )
    if preview:
        connection.execute(text("UPDATE sessions SET is_preview = true WHERE id = :id"), {"id": session_id})
    return session_id


def _participant(db, run, family, tenant, group, index, session_id, launched_at, revoked, role):
    db.add(
        AssessmentParticipantModel(
            id=str(uuid4()),
            organization_id=tenant,
            run_id=run,
            task_family_id=family,
            session_id=session_id,
            participant_label="Synthetic participant",
            participant_email="synthetic@example.invalid",
            launch_token_hash=uuid4().hex * 2,
            attempt_group_id=group,
            attempt_index=index,
            attempt_role=role,
            launched_at=launched_at,
            revoked_at=datetime.now(timezone.utc) if revoked else None,
        )
    )


def add_group(
    engine, run, *, hours=1, task1_revoked=False, task2=None, family=FAMILY, tenant=TENANT, role="baseline_evidence"
):
    """One attempt group whose Task 1 is scored. task2: None (no row), row, launched or revoked.

    role "single" is a single-attempt participant: no group id and no attempt index.
    """
    now, single = datetime.now(timezone.utc), role == "single"
    group, index = (None, None) if single else (str(uuid4()), 1)
    with Session(engine) as db, db.begin():
        task1 = _session(db.connection(), family, tenant, "scored")
        _participant(db, run, family, tenant, group, index, task1, now - timedelta(hours=hours), task1_revoked, role)
        if task2 is not None:
            task2_session = _session(db.connection(), family, tenant, "scored") if task2 == "launched" else None
            launched = now if task2_session else None
            _participant(db, run, family, tenant, group, 2, task2_session, launched, task2 == "revoked", "final_memo")


def add_session(
    engine, status, *, preview=False, created=0, updated=None, events=(), score_run=None, score_mode="live"
):
    """A target-family session created `created` hours ago. events: (actor, hours ago) pairs.

    score_run: hours since a `score_mode` score run started on the session, or None for no score run.
    """
    now = datetime.now(timezone.utc)
    with engine.begin() as connection:
        session_id = _session(
            connection, FAMILY, TENANT, status, preview=preview, created=now - timedelta(hours=created)
        )
        if updated is not None:
            connection.execute(
                text("UPDATE sessions SET updated_at = :at WHERE id = :id"),
                {"at": now - timedelta(hours=updated), "id": session_id},
            )
        for position, (actor, hours) in enumerate(events, start=1):
            connection.execute(
                text("""INSERT INTO event_logs (
                id, tenant_id, session_id, event_type, payload, created_at, stream_position, occurred_at,
                schema_version, actor, producer_event_id
            ) VALUES (:id, :tenant, :session_id, 'synthetic_event', '{}'::json, :at, :position, :at,
                '0.3.0', :actor, :id)"""),
                {
                    "id": str(uuid4()),
                    "tenant": TENANT,
                    "session_id": session_id,
                    "at": now - timedelta(hours=hours),
                    "position": position,
                    "actor": actor,
                },
            )
        if score_run is not None:
            connection.execute(
                text("""INSERT INTO score_runs (
                id, tenant_id, session_id, scorer_version, rubric_record_id, rubric_version, status, is_current,
                created_at, mode
            ) VALUES (:id, :tenant, :session_id, 'synthetic', 'rubric', 'v1', 'running', false, :at, :mode)"""),
                {
                    "id": str(uuid4()),
                    "tenant": TENANT,
                    "session_id": session_id,
                    "at": now - timedelta(hours=score_run),
                    "mode": score_mode,
                },
            )


@pytest.fixture()
def seed(owner_engine):
    """Target family, both runs, and rows that no guard counts: other families, ended groups."""

    def build(*, flow=MOVES, target_tenant=TENANT, run_status=("active", "active"), attempts=2):
        attempt_keys = ["attempt_1", "attempt_2"][:attempts]
        with owner_engine.begin() as connection:
            _family(connection, target_tenant, FAMILY, flow)
            _family(connection, TENANT, SIBLING, MOVES)
            _family(connection, OTHER_TENANT, OTHER, MOVES)
        runs = [*zip(RUNS, run_status), (CLOSED_RUN, "closed")]
        with Session(owner_engine) as db, db.begin():
            for run_id, status in runs:
                db.add(
                    AssessmentRunModel(
                        id=run_id,
                        organization_id=target_tenant,
                        task_family_id=FAMILY,
                        title="Synthetic run",
                        status=status,
                        attempt_keys=attempt_keys,
                    )
                )
            db.add(
                AssessmentRunModel(
                    id=SIBLING_RUN,
                    organization_id=TENANT,
                    task_family_id=SIBLING,
                    title="Sibling run",
                    status="active",
                    attempt_keys=attempt_keys,
                )
            )
            db.add(
                AssessmentRunModel(
                    id=OTHER_RUN,
                    organization_id=OTHER_TENANT,
                    task_family_id=OTHER,
                    title="Other run",
                    status="active",
                    attempt_keys=attempt_keys,
                )
            )
        if target_tenant != TENANT or not run_status:
            return
        add_group(owner_engine, RUNS[0], hours=25)
        add_group(owner_engine, RUNS[0], task2="launched")
        add_group(owner_engine, RUNS[1], task1_revoked=True)
        add_group(owner_engine, RUNS[1], task2="revoked")
        add_group(owner_engine, CLOSED_RUN)
        add_group(owner_engine, SIBLING_RUN, family=SIBLING)
        add_session(owner_engine, "void")
        with owner_engine.begin() as connection:
            _session(connection, SIBLING, TENANT, "active")
            _session(connection, OTHER, OTHER_TENANT, "active")

    yield build
    families = [FAMILY, SIBLING, OTHER]
    with owner_engine.begin() as connection:
        for table in ("event_logs", "score_runs"):
            connection.execute(
                text(
                    f"DELETE FROM {table} WHERE session_id IN (SELECT id FROM sessions WHERE task_family_id = ANY(:ids))"
                ),
                {"ids": families},
            )
        for table in ("assessment_participants", "sessions", "assessment_runs"):
            connection.execute(text(f"DELETE FROM {table} WHERE task_family_id = ANY(:ids)"), {"ids": families})
        cases = (
            connection.execute(
                text("DELETE FROM task_families WHERE id = ANY(:ids) RETURNING case_id"), {"ids": families}
            )
            .scalars()
            .all()
        )
        connection.execute(text("DELETE FROM case_specs WHERE id = ANY(:ids)"), {"ids": list(cases)})


def _rows(engine):
    with engine.connect() as connection:
        return {
            table: {
                # row_to_json keeps json text, so rows from other files that hold \u0000 still read.
                row.id: json.loads(row.data)
                for row in connection.execute(text(f"SELECT t.id, row_to_json(t)::text AS data FROM public.{table} t"))
            }
            for table in TABLES
        }


def _without_target_flow(rows):
    flow = rows["task_families"][FAMILY].pop("flow_config")
    return flow, rows


def test_switch_changes_only_the_two_keys_and_reports(seed, owner_engine, runtime_role_url, capsys):
    seed()
    before_flow, before = _without_target_flow(_rows(owner_engine))
    apply_scoped_one_shot(database_url=runtime_role_url, filename=SWITCH)
    after_flow, after = _without_target_flow(_rows(owner_engine))
    assert after_flow == {**before_flow, "scoring_protocol": "steps_v1", "scoring_binding": shipped_pins("study1")}
    assert after == before
    assert TaskFamilyFlowConfig.model_validate(after_flow).scoring_protocol == "steps_v1"
    assert capsys.readouterr().out.splitlines() == [
        f"schema-one-shot: NOTICE recovery-day-steps-switch: guard c {LEFT.format(0, 0, 0)}",
        f"schema-one-shot: NOTICE recovery-day-steps-switch: family {FAMILY} scoring_protocol moves_v1 -> "
        f"steps_v1 (binding study1); runs not closed on the family: {RUNS[0]}, {RUNS[1]}",
    ]


def _refuses(owner_engine, runtime_role_url, script, refusal):
    before = _rows(owner_engine)
    with pytest.raises(RaiseException, match=re.escape(refusal)):
        apply_scoped_one_shot(database_url=runtime_role_url, filename=script)
    assert _rows(owner_engine) == before


@pytest.mark.parametrize(
    ("flow", "refusal"),
    [
        (LEGACY, f"{NAME}: guard a (family on moves_v1) refused: 0 of 1 family on moves_v1 (scoring_protocol legacy)"),
        (STEPS, f"{NAME}: guard a (family on moves_v1) refused: 0 of 1 family on moves_v1 (scoring_protocol steps_v1)"),
    ],
    ids=["legacy", "steps"],
)
def test_guard_a_refuses_a_family_on_another_protocol(seed, owner_engine, runtime_role_url, flow, refusal):
    seed(flow=flow)
    _refuses(owner_engine, runtime_role_url, SWITCH, refusal)


def test_guard_a_refuses_the_family_in_another_tenant(seed, owner_engine, runtime_role_url):
    seed(target_tenant=OTHER_TENANT)
    _refuses(
        owner_engine,
        runtime_role_url,
        SWITCH,
        f"{NAME}: guard a (family on moves_v1) refused: 0 of 1 family on moves_v1 (family not found)",
    )


@pytest.mark.parametrize(("run_status", "count"), [(("active", "closed"), 1), ((), 0)], ids=["one-closed", "none"])
def test_guard_b_refuses_unless_both_runs_are_open(seed, owner_engine, runtime_role_url, run_status, count):
    seed(run_status=run_status)
    _refuses(
        owner_engine,
        runtime_role_url,
        SWITCH,
        f"{NAME}: guard b (both runs open on the family) refused: {count} of 2 runs",
    )


@pytest.mark.parametrize(
    ("status", "previews", "counts"),
    [
        ("active", 0, "1 sessions (1 active, 0 submitted, 0 other); 0 previews not counted"),
        ("submitted", 1, "1 sessions (0 active, 1 submitted, 0 other); 1 previews not counted"),
    ],
    ids=["active", "submitted-and-preview"],
)
def test_guard_c_refuses_a_session_not_yet_scored(seed, owner_engine, runtime_role_url, status, previews, counts):
    seed()
    add_session(owner_engine, status)
    for _ in range(previews):
        add_session(owner_engine, "active", preview=True)
    _refuses(owner_engine, runtime_role_url, SWITCH, f"{NAME}: {GUARD_C}: {counts}")


@pytest.mark.parametrize(
    "activity",
    [
        ("active", {"updated": 23}),
        ("active", {"events": [("candidate", 30), ("candidate", 23)]}),
        # A score start writes score_runs only, not sessions or event_logs.
        ("submitted", {"updated": 30, "score_run": 1}),
    ],
    ids=["updated", "candidate-event", "live-score-run"],
)
def test_guard_c_refuses_an_older_session_with_activity_in_24_hours(seed, owner_engine, runtime_role_url, activity):
    seed()
    status, kwargs = activity
    add_session(owner_engine, status, created=48, **kwargs)
    active = int(status == "active")
    counts = f"1 sessions ({active} active, {1 - active} submitted, 0 other); 0 previews not counted"
    _refuses(owner_engine, runtime_role_url, SWITCH, f"{NAME}: {GUARD_C}: {counts}")


def test_guard_c_leaves_older_open_sessions_and_counts_them(seed, owner_engine, runtime_role_url, capsys):
    seed()
    # A system event (a sweep or scorer write) is not candidate activity.
    add_session(owner_engine, "active", created=25, events=[("candidate", 25), ("system", 1)])
    add_session(owner_engine, "submitted", created=48, updated=25, score_run=25)
    add_session(owner_engine, "active", created=48, preview=True)
    before = _rows(owner_engine)
    apply_scoped_one_shot(database_url=runtime_role_url, filename=SWITCH)
    after = _rows(owner_engine)
    assert after["sessions"] == before["sessions"]
    assert after["task_families"][FAMILY]["flow_config"] == STEPS
    assert capsys.readouterr().out.splitlines()[0] == (
        f"schema-one-shot: NOTICE {NAME}: guard c {LEFT.format(2, 1, 1)}"
    )


def test_guard_c_ignores_a_lab_import_score_run(seed, owner_engine, runtime_role_url, capsys):
    seed()
    # record_score_version writes a lab-import run; no person or job acts.
    add_session(owner_engine, "submitted", created=48, updated=30, score_run=0, score_mode="lab_import")
    apply_scoped_one_shot(database_url=runtime_role_url, filename=SWITCH)
    assert capsys.readouterr().out.splitlines()[0] == (
        f"schema-one-shot: NOTICE {NAME}: guard c {LEFT.format(1, 0, 1)}"
    )


def test_guard_d_refuses_a_group_that_can_still_launch_task2(seed, owner_engine, runtime_role_url):
    seed()
    add_group(owner_engine, RUNS[0])
    add_group(owner_engine, RUNS[1], task2="row")
    # Only a baseline_evidence Task 1 has a Task 2 (_ensure_next_assessment_attempt).
    add_group(owner_engine, RUNS[0], role="single")
    _refuses(
        owner_engine,
        runtime_role_url,
        SWITCH,
        f"{NAME}: guard d (no attempt group with Task 1 done and an open Task 2 launch) refused: 2 attempt groups",
    )


def _draft_run(seed, engine):
    seed(run_status=("draft", "active"))


def _active_preview(seed, engine):
    seed()
    add_session(engine, "active", preview=True)


def _single_attempt_runs(seed, engine):
    seed(attempts=1)
    add_group(engine, RUNS[0], role="single")
    # A baseline_evidence Task 1 in a one-attempt run has no Task 2 either.
    add_group(engine, RUNS[1])


@pytest.mark.parametrize("setup", [_draft_run, _active_preview, _single_attempt_runs], ids=lambda f: f.__name__[1:])
def test_the_script_runs_past_rows_that_launch_allows_or_that_have_no_task2(seed, owner_engine, runtime_role_url, setup):
    setup(seed, owner_engine)
    apply_scoped_one_shot(database_url=runtime_role_url, filename=SWITCH)
    with owner_engine.connect() as connection:
        stored = connection.execute(text("SELECT flow_config FROM task_families WHERE id = :id"), {"id": FAMILY})
        assert stored.scalar_one() == STEPS
