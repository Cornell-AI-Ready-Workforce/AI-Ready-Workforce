from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy import update

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.services.job_reads import get_latest_job_states, permanently_failed_jobs
from app.services.jobs import get_latest_job_for_target


def test_latest_job_states_equal_the_single_target_read(client):
    del client
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    rows = [  # target, target type, job type, status, second
        ("a", "session", "score", "failed_permanent", 1), ("a", "session", "score", "completed", 0),
        ("b", "session", "score", "failed_permanent", 0), ("b", "session", "score", "pending", 0),
        ("b", "session", "annotate_segments", "completed", 2), ("b", "email_delivery", "score", "completed", 2),
        ("c", "session", "annotate_segments", "completed", 0),
    ]
    with SessionLocal() as db:
        db.add_all(JobRunModel(
            id=str(uuid4()), tenant_id="tenant_a", created_by="test", job_type=job_type, target_type=target_type,
            target_id=target, status=status, request_payload={}, created_at=start + timedelta(seconds=second),
        ) for target, target_type, job_type, status, second in rows)
        db.commit()

    states = get_latest_job_states("tenant_a", target_type="session", job_type="score")

    assert set(states) == {"a", "b"}
    for target, state in states.items():
        job = get_latest_job_for_target("tenant_a", target_type="session", target_id=target, job_type="score")
        assert state == (job.job_id, job.status)


def test_permanently_failed_jobs_leaves_out_a_job_that_another_retry_requeued(client):
    del client
    with SessionLocal() as db:
        db.add_all(JobRunModel(
            id=str(uuid4()), tenant_id="tenant_a", created_by="test", job_type="score", target_type="session",
            target_id=target, status="failed_permanent", request_payload={},
        ) for target in "ab")
        db.commit()
    failed = permanently_failed_jobs("tenant_a", ["a", "b", "c"], target_type="session", job_type="score")
    assert next(failed)[0] == "a"
    with SessionLocal() as db:
        db.execute(update(JobRunModel).where(JobRunModel.target_id == "b").values(status="pending"))
        db.commit()
    assert list(failed) == []
