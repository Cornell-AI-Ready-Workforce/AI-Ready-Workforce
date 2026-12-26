"""The launch fence against the open-runs draft 13 switch, on two PostgreSQL connections (wiring S13)."""

import threading
import time
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.core.principal_context import PrincipalContext, with_principal
from app.models.instruments import TaskFamilyModel
from app.repositories.sql_store import SQLStore
from app.schemas.score_protocols import ScoringProtocolRetiredError
from app.schemas.sessions import Session
from app.services import assessment_launch_insert
from tests.recovery_day_sql_scope import apply_scoped_one_shot
from tests_tenancy_postgres.test_event_stream_append_only import _factory
from tests_tenancy_postgres import test_recovery_day_steps_switch as switch_tests
from tests_tenancy_postgres.test_recovery_day_steps_switch import FAMILY, MOVES, OTHER_TENANT, STEPS, SWITCH, TENANT

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

REFUSAL = {"detail": "launch_family_changed", "retryable": True}
# The switch tests' seed fixture: target family, both runs and rows no guard counts.
seed = switch_tests.seed


@pytest.fixture()
def launch_store(runtime_engine, monkeypatch):
    factory = _factory(runtime_engine)
    monkeypatch.setattr(
        assessment_launch_insert, "store", SQLStore(session_factory=factory, tenant_session_factory=factory)
    )


def _principal(tenant):
    return with_principal(PrincipalContext(tenant_id=tenant, user_id="launch", actor_type="staff", roles=()))


def _read_flow():
    """Launch's unlocked family read, in its own transaction (connection 1)."""
    with assessment_launch_insert.store.sessions._session_factory() as db:
        return db.execute(select(TaskFamilyModel.flow_config).where(TaskFamilyModel.id == FAMILY)).scalar_one()


def _launch_session(flow, unit=None):
    snapshot = dict.fromkeys(
        ("task_family", "variant", "pack", "rubric", "attempt", "simulation_spec", "session_scoring_policy"), {}
    )
    snapshot.update(
        snapshot_version=1,
        task_prompt="Synthetic prompt",
        flow_config=flow,
        case={"id": str(uuid4()), "tenant_id": TENANT, "title": "Synthetic case", "scenario": "Scenario"},
    )
    if unit is not None:
        snapshot["scoring_unit"] = unit
    return Session(tenant_id=TENANT, task_family_id=FAMILY, candidate_id="synthetic", instrument_snapshot=snapshot)


def _stored(owner_engine, session):
    with owner_engine.connect() as connection:
        query = text("SELECT count(*) FROM sessions WHERE id = :id")
        return connection.execute(query, {"id": str(session.id)}).scalar_one()


def test_a_launch_that_read_moves_refuses_after_the_switch_commits(seed, launch_store, owner_engine, runtime_role_url):
    seed()
    with _principal(TENANT):
        session = _launch_session(_read_flow())
    assert session.instrument_snapshot["flow_config"] == MOVES
    apply_scoped_one_shot(database_url=runtime_role_url, filename=SWITCH)
    with _principal(TENANT), pytest.raises(HTTPException) as refused:
        assessment_launch_insert.insert_launch_session(session)
    assert (refused.value.status_code, refused.value.detail) == (409, REFUSAL)
    assert _stored(owner_engine, session) == 0
    # The retry reads the family again. Draft 13 launches only once the family holds its unit
    # (recovery-day-unit.sql), so the retry freezes one; the insert checks only that it is there.
    with _principal(TENANT), pytest.raises(HTTPException) as unbound:
        assessment_launch_insert.insert_launch_session(_launch_session(_read_flow()))
    assert (unbound.value.status_code, unbound.value.detail) == (409, "scoring_unit_required")
    with _principal(TENANT):
        retry = _launch_session(_read_flow(), unit={"version_label": "recovery_day_v1"})
        assessment_launch_insert.insert_launch_session(retry)
    assert retry.instrument_snapshot["flow_config"]["scoring_protocol"] == "steps_v1"
    assert _stored(owner_engine, retry) == 1


def _wait_for_a_lock_wait(owner_engine):
    # The switch's lock_timeout is 5 s; release the launch before it.
    deadline = time.monotonic() + 3
    with owner_engine.connect() as connection:
        while time.monotonic() < deadline:
            # pg_locks covers the whole server, so it also shows lock waits of parallel workers.
            if connection.execute(text(
                "SELECT count(*) FROM pg_stat_activity "
                "WHERE datname = current_database() AND wait_event_type = 'Lock'"
            )).scalar_one():
                return True
            connection.rollback()
            time.sleep(0.05)
    return False


def test_the_switch_waits_for_a_launch_insert_that_refuses_the_retired_family(
    seed, launch_store, owner_engine, runtime_role_url, monkeypatch
):
    # L541: an insert that read moves_v1 refuses under the share lock, so the switch counts no session.
    seed()
    locked, release, errors = threading.Event(), threading.Event(), {}
    refuse = assessment_launch_insert.refuse_retired_protocol

    def hold_the_share_lock(protocol):
        locked.set()
        assert release.wait(10)
        return refuse(protocol)

    monkeypatch.setattr(assessment_launch_insert, "refuse_retired_protocol", hold_the_share_lock)
    session = _launch_session(MOVES)

    def launch():
        with _principal(TENANT):
            assessment_launch_insert.insert_launch_session(session)

    def switch():
        apply_scoped_one_shot(database_url=runtime_role_url, filename=SWITCH)

    def run(name, call):
        try:
            call()
        except Exception as exc:  # The main thread asserts on it.
            errors[name] = exc

    launcher = threading.Thread(target=run, args=("launch", launch))
    switcher = threading.Thread(target=run, args=("switch", switch))
    launcher.start()
    assert locked.wait(10)
    switcher.start()
    waited = _wait_for_a_lock_wait(owner_engine)
    release.set()
    launcher.join(15)
    switcher.join(15)
    assert waited
    assert isinstance(errors["launch"], ScoringProtocolRetiredError)
    assert "switch" not in errors
    assert _stored(owner_engine, session) == 0
    with owner_engine.connect() as connection:
        flow = connection.execute(text("SELECT flow_config FROM task_families WHERE id = :id"), {"id": FAMILY})
        assert flow.scalar_one() == STEPS


def test_a_launch_cannot_insert_under_another_tenants_family(seed, launch_store, owner_engine):
    seed()
    session = _launch_session(MOVES)
    # The session claims the family's tenant; forced RLS on the principal's tenant hides the family row.
    with _principal(OTHER_TENANT), pytest.raises(HTTPException) as refused:
        assessment_launch_insert.insert_launch_session(session)
    assert (refused.value.status_code, refused.value.detail) == (409, REFUSAL)
    assert _stored(owner_engine, session) == 0
