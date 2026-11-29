"""Integration integrity checks around evidence-stream projections."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from app.db.session import SessionLocal
from app.models.entities import (
    ReportModel,
    ScoreResultModel,
    ScoreRunModel,
)
from app.schemas.contracts import (
    EmployerSessionView,
    Interpretation,
    Report,
    ReviewQueueItem,
)
from app.repositories.runtime import scoring_repository
from app.services.score_run import record_score_run
from test_score_replay import _rubric, _score_result, _seed_submitted_session


def _employer_payload(
    session_id: UUID,
    *,
    review_status: str = "in_review",
) -> dict:
    return EmployerSessionView(
        session_id=session_id,
        tenant_id="tenant_a",
        candidate_id="candidate",
        candidate_label="candidate",
        session_status="scored",
        report_available=True,
        review_status=review_status,
    ).model_dump(mode="json")


@pytest.mark.parametrize("mismatched_field", ["session_id", "tenant_id"])
def test_finalize_rejects_cross_identity_employer_cache_payload(
    client,
    mismatched_field: str,
) -> None:
    session_id = uuid4()
    _seed_submitted_session(session_id)
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    score = _score_result(session_id, score_run_id=UUID(run["id"]))
    report = Report(
        session_id=session_id,
        score_result=score,
        interpretation=Interpretation(summary="projection integrity"),
    )
    employer_payload = _employer_payload(session_id)
    employer_payload[mismatched_field] = (
        str(uuid4()) if mismatched_field == "session_id" else "tenant_b"
    )

    with pytest.raises(ValueError, match=f"employer session view {mismatched_field}"):
        scoring_repository.finalize_score_attempt(
            tenant_id="tenant_a",
            session_id=session_id,
            run_id=run["id"],
            score_result=score,
            report=report,
            scorer_version="0.2.0",
            model_id_served=None,
            projection_version="1.0.0",
            stream_position=None,
            employer_session_view_payload=employer_payload,
        )


def test_finalize_rejects_a_mismatched_steps_score_without_writing(client) -> None:
    session_id = uuid4()
    _seed_submitted_session(session_id)
    run_id = uuid4()
    with SessionLocal() as db:
        db.add(
            ScoreRunModel(
                id=str(run_id),
                tenant_id="tenant_a",
                session_id=str(session_id),
                scorer_version="0.2.0",
                rubric_record_id="r1",
                rubric_version="1.0",
                status="running",
                is_current=False,
            )
        )
        db.commit()
    valid = _score_result(session_id, score_run_id=run_id)
    # The report model refuses a mismatched result, so only the finalized result carries it.
    score = valid.model_copy(update={"overall_score": 0.5})
    report = Report(
        session_id=session_id,
        score_result=valid,
        interpretation=Interpretation(summary="must reject a mismatched score"),
    )

    with pytest.raises(ValueError, match="steps_score_record_mismatch"):
        scoring_repository.finalize_score_attempt(
            tenant_id="tenant_a",
            session_id=session_id,
            run_id=str(run_id),
            score_result=score,
            report=report,
            scorer_version="0.2.0",
            model_id_served=None,
        )

    with SessionLocal() as db:
        assert db.get(ScoreResultModel, str(score.id)) is None
        assert db.get(ReportModel, str(session_id)) is None


def test_finalize_materializes_review_item_with_employer_cache(client) -> None:
    session_id = uuid4()
    _seed_submitted_session(session_id)
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    score = _score_result(session_id, score_run_id=UUID(run["id"]))
    report = Report(
        session_id=session_id,
        score_result=score,
        interpretation=Interpretation(summary="atomic projection materialization"),
    )
    review_item = ReviewQueueItem(
        session_id=session_id,
        tenant_id="tenant_a",
        reason="mandatory_review_policy",
        created_by="test",
    )

    scoring_repository.finalize_score_attempt(
        tenant_id="tenant_a",
        session_id=session_id,
        run_id=run["id"],
        score_result=score,
        report=report,
        scorer_version="0.2.0",
        model_id_served=None,
        projection_version="1.0.0",
        stream_position=None,
        employer_session_view_payload=_employer_payload(session_id),
        review_item=review_item,
    )

    saved_review_item = scoring_repository.get_review_item(session_id)
    assert saved_review_item is not None
    assert saved_review_item.session_id == review_item.session_id
    assert saved_review_item.tenant_id == review_item.tenant_id
    assert saved_review_item.status == "open"
    assert saved_review_item.reason == review_item.reason


def test_finalize_rejects_malformed_employer_cache_payload(client) -> None:
    session_id = uuid4()
    _seed_submitted_session(session_id)
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    score = _score_result(session_id, score_run_id=UUID(run["id"]))
    report = Report(
        session_id=session_id,
        score_result=score,
        interpretation=Interpretation(summary="reject malformed employer view"),
    )

    with pytest.raises(ValueError):
        scoring_repository.finalize_score_attempt(
            tenant_id="tenant_a",
            session_id=session_id,
            run_id=run["id"],
            score_result=score,
            report=report,
            scorer_version="0.2.0",
            model_id_served=None,
            projection_version="1.0.0",
            stream_position=None,
            employer_session_view_payload={
                "session_id": str(session_id),
                "tenant_id": "tenant_a",
                "session_status": "scored",
            },
        )
