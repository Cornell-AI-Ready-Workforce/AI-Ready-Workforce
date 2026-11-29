"""The score-job row helper and the score_results moves column one-shot."""

from uuid import uuid4

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from helpers import ensure_job_run


def running_job(session):
    from datetime import datetime, timedelta, timezone

    job_id = ensure_job_run(uuid4(), session_id=session.id, attempt_count=1)
    with SessionLocal() as db:
        job = db.get(JobRunModel, job_id)
        job.request_payload = {"session_id": str(session.id)}
        job.lease_owner = "test-worker"
        job.lease_expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
        db.commit()
        db.refresh(job)
        db.expunge(job)
    return job


def test_score_results_column_one_shot_is_bounded_and_repeatable(client):
    from pathlib import Path
    from sqlalchemy import text
    script = (Path(__file__).resolve().parents[3] / "deploy/aws/one-shots/score-results-moves-columns.sql").read_text()
    with SessionLocal() as db:
        for _ in range(2):
            for statement in script.split(";"):
                if not statement.strip():
                    continue
                if statement.strip().startswith("ALTER TABLE"):
                    assert db.execute(text("SHOW lock_timeout")).scalar_one() == "5s"
                    assert db.execute(text("SHOW statement_timeout")).scalar_one() == "1min"
                db.execute(text(statement))
            columns = dict(db.execute(text("SELECT column_name, data_type FROM information_schema.columns WHERE table_schema='public' AND table_name='score_results' AND column_name IN ('scoring_protocol', 'session_record')")).all())
            assert columns == {"scoring_protocol": "character varying", "session_record": "json"}
