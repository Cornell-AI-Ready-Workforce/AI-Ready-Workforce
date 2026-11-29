"""Original-job boundary reads retain forced tenant scope and zero-checkpoint lineage."""

from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.models.jobs import JobRunModel
from app.services import steps_checkpoint_store
from tests_tenancy_postgres.test_score_history_append_only import _seed_session, _insert_job_run, _insert_running_run

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.mark.parametrize("legacy", [False, True])
def test_original_boundary_is_scoped_to_the_claimed_tenant_and_logical_job(owner_engine, runtime_engine, monkeypatch, legacy):
    rows = []
    for index in range(2):
        tenant, session_id, job_id, run_id = (str(uuid4()) for _ in range(4))
        _seed_session(owner_engine, tenant, session_id)
        _insert_job_run(owner_engine, tenant, job_id, session_id, attempt_count=2)
        _insert_running_run(owner_engine, tenant, session_id, run_id, job_id=job_id, job_attempt=1)
        with Session(owner_engine) as db, db.begin():
            from app.models.entities import ScoreRunModel
            if not legacy:
                db.get(ScoreRunModel, run_id).judge_checkpoint_provenance = {
                    "event_boundary_version": 1, "event_boundaries": {session_id: index + 7}}
            job = db.get(JobRunModel, job_id)
            db.expunge(job)
        rows.append((tenant, session_id, job))
    active = rows[0][0]

    @contextmanager
    def scoped(_tenant):
        with Session(runtime_engine) as db:
            db.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {"tenant": active})
            yield db

    monkeypatch.setattr(steps_checkpoint_store, "get_session_for_tenant", scoped)
    first, second = rows
    assert steps_checkpoint_store.original_job_event_boundaries(first[2]) == (None if legacy else {first[1]: 7})
    with scoped(active) as db:
        assert steps_checkpoint_store.freeze_job_event_boundaries(db, first[2], [])["event_boundaries"] == {first[1]: 0 if legacy else 7}
    active = second[0]
    with pytest.raises(RuntimeError, match="^score_attempt_superseded$"):
        steps_checkpoint_store.original_job_event_boundaries(first[2])
    with scoped(active) as db, pytest.raises(RuntimeError, match="^score_attempt_superseded$"):
        steps_checkpoint_store.freeze_job_event_boundaries(db, first[2], [])
    assert steps_checkpoint_store.original_job_event_boundaries(second[2]) == (None if legacy else {second[1]: 8})
