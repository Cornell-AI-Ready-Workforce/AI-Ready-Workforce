from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.models.sessions import SessionSegmentModel
from app.providers.smoke_provider import SmokeProvider
from app.services import evaluation_jobs, jobs, session_segments
from helpers import create_frozen_session
from test_session_segments import _session


def test_versioned_segment_job_survives_worker_roll(client, monkeypatch):
    session = _session()
    monkeypatch.setattr(session_segments, "segment_classification_version", lambda: "new")
    job_id = session_segments.enqueue_session_segments(session.id, tenant_id="tenant_a")
    monkeypatch.setattr(
        evaluation_jobs, "get_evaluator_provider", lambda **_: SmokeProvider(agent_type="evaluator"),
    )

    monkeypatch.setattr(session_segments, "segment_classification_version", lambda: "old")
    assert jobs.process_jobs_once(worker_id="old-worker")
    monkeypatch.setattr(session_segments, "segment_classification_version", lambda: "new")
    jobs.process_jobs_once(worker_id="new-worker")

    with SessionLocal() as db:
        results = [(row.status, row.result_payload) for row in db.scalars(
            select(JobRunModel).where(JobRunModel.target_id == str(session.id))
        )]
        segments = list(db.scalars(
            select(SessionSegmentModel).where(SessionSegmentModel.session_id == str(session.id))
        ))
        assert segments, f"no annotations after the roll, job statuses and results: {results}"
        assert len(results) == 1
        assert {segment.classifier_version for segment in segments} == {"old"}
        job = db.get(JobRunModel, str(job_id))
        assert job.status == "completed"
        assert job.result_payload["annotated"] is True
        assert job.result_payload["classifier_version"] == "old"
        assert job.result_payload["segment_count"] == len(segments)


def test_versioned_segment_job_reuses_existing_annotations(client, monkeypatch):
    session = _session()
    monkeypatch.setattr(session_segments, "segment_classification_version", lambda: "old")
    session_segments.enqueue_session_segments(session.id, tenant_id="tenant_a")
    monkeypatch.setattr(
        evaluation_jobs, "get_evaluator_provider", lambda **_: SmokeProvider(agent_type="evaluator"),
    )
    assert jobs.process_jobs_once(worker_id="old-worker")

    monkeypatch.setattr(session_segments, "segment_classification_version", lambda: "new")
    job_id = session_segments.enqueue_session_segments(session.id, tenant_id="tenant_a")
    monkeypatch.setattr(session_segments, "segment_classification_version", lambda: "old")

    def unexpected_provider(**_):
        raise AssertionError("existing annotations must not call the provider")

    monkeypatch.setattr(evaluation_jobs, "get_evaluator_provider", unexpected_provider)
    assert jobs.process_jobs_once(worker_id="old-worker")

    with SessionLocal() as db:
        job = db.get(JobRunModel, str(job_id))
        assert job.status == "completed"
        assert job.result_payload == {"annotated": True}
        versions = set(db.scalars(select(SessionSegmentModel.classifier_version).where(
            SessionSegmentModel.session_id == str(session.id),
        )))
        assert versions == {"old"}


def test_a_session_without_messages_is_annotated_without_a_model_call(client, monkeypatch):
    class Provider(SmokeProvider):
        def annotate_segments(self, prompt, *, context=None, **kwargs):
            raise AssertionError("a session without messages needs no model call")

    session = create_frozen_session(status="submitted", final_response="Final memo.")
    job_id = session_segments.enqueue_session_segments(session.id, tenant_id="tenant_a")
    monkeypatch.setattr(evaluation_jobs, "get_evaluator_provider", lambda **_: Provider(agent_type="evaluator"))
    assert jobs.process_jobs_once()
    with SessionLocal() as db:
        job = db.get(JobRunModel, str(job_id))
        assert job.status == "completed"
        assert job.result_payload["annotated"] is True
        assert job.result_payload["segment_count"] == 0
        assert db.scalar(select(SessionSegmentModel.session_id).limit(1)) is None
