from uuid import UUID, uuid4

import pytest

from helpers import (
    create_frozen_session,
    ensure_session,
    ensure_task_family,
    persist_scored_result,
    steps_score,
)
from app.db.session import SessionLocal
from app.models.entities import ScoreResultModel, ScoreRunModel
from app.schemas.contracts import (
    EvaluatorConformance,
    Interpretation,
    Report,
    ReviewQueueItem,
    ScoreResult,
)
from app.schemas.sessions import (
    Session,
)
from app.schemas.cases import Rubric
from app.repositories.runtime import (
    case_repository,
    scoring_repository,
    session_repository,
)
from session_fixture_writes import save_session_in_status


@pytest.mark.parametrize(
    ("update", "error_code"),
    [
        ({"overall_score": 0.5}, "steps_score_record_mismatch"),
        ({"confidence": 0.5}, "steps_score_record_required"),
    ],
)
def test_scoring_repository_rejects_an_invalid_steps_score_without_writing(
    client,
    update,
    error_code,
):
    session_id = uuid4()
    ensure_session(session_id)
    run_id = uuid4()
    with SessionLocal() as db:
        db.add(
            ScoreRunModel(
                id=str(run_id),
                tenant_id="tenant_a",
                session_id=str(session_id),
                scorer_version="0.4.0",
                rubric_record_id="test-rubric",
                rubric_version="0.1.0",
                status="running",
                is_current=False,
            )
        )
        db.commit()
    invalid = steps_score(session_id).model_copy(update={**update, "score_run_id": UUID(str(run_id))})

    with pytest.raises(ValueError, match=error_code):
        scoring_repository.save_score(invalid)

    with SessionLocal() as db:
        assert db.get(ScoreResultModel, str(invalid.id)) is None


@pytest.mark.parametrize("owner", [None, "", "   "])
def test_save_rubric_requires_owner(client, owner):
    from app.repositories.store import store
    rubric = Rubric(dimensions=[], failure_modes=[])
    with pytest.raises(ValueError, match="rubric_owner_tenant_required"):
        case_repository.save_rubric(rubric, owner_tenant_id=owner)
    assert store.rubrics.get(rubric.id) is None
    with pytest.raises(TypeError, match="owner_tenant_id"):
        case_repository.save_rubric(rubric)
    assert store.rubrics.get(rubric.id) is None






def test_session_repository_rejects_empty_instrument_snapshot(client):
    session = Session(
        tenant_id="tenant_a",
        task_family_id=uuid4(),
        candidate_id="candidate_without_instrument",
    )
    ensure_task_family(str(session.task_family_id), tenant_id=session.tenant_id)

    with pytest.raises(ValueError, match="session_instrument_snapshot_missing"):
        session_repository.save_session(session)


def test_session_repository_keeps_void_status_terminal(client):
    session = create_frozen_session(candidate_id="candidate_void_terminal", status="active")
    voided = session.model_copy(update={"status": "void"})
    session_repository.save_session(voided)

    with pytest.raises(ValueError, match="session_void_status_terminal"):
        session_repository.save_session(
            voided.model_copy(update={"status": "submitted"})
        )

    persisted = session_repository.get_session(session.id)
    assert persisted is not None
    assert persisted.status == "void"


def test_scoring_repository_roundtrip(client):
    # Phase 2A.3 prerequisite: pre-create a Session row so the
    # tenant_parent auto-resolution in sql_store.SQLRowMap finds a parent
    # to populate tenant_id from. Without this, score_results.tenant_id
    # would resolve to NULL — fine while the column is nullable, but the
    # NOT NULL contract migration will refuse.
    session = create_frozen_session(candidate_id="candidate_repo_test")
    save_session_in_status(
        session.model_copy(update={"status": "submitted"})
    )
    session_id = session.id
    score = ScoreResult.model_validate(steps_score(session_id).model_dump() | dict(
        objective_metrics={"query_error_rate": 0.0},
        trigger_codes=["low_confidence"],
        trigger_evidence={
            "low_confidence": [
                {
                    "source": "score_summary",
                    "detail": "Repository roundtrip retains trigger evidence.",
                    "metric_name": "confidence",
                    "metric_value": 0.91,
                }
            ]
        },
        evaluator_conformance=EvaluatorConformance(
            status="valid",
            evaluator_used=True,
            schema_valid=True,
            dimension_outputs_expected=1,
            dimension_outputs_valid=1,
            holistic_output_valid=True,
            llm_calls_used=2,
            llm_call_budget=8,
        ),
    ))
    interpretation = Interpretation(summary="Strong evidence reasoning.", suggestions=["Proceed to calibration round."])
    report = Report(session_id=session_id, score_result=score, interpretation=interpretation)
    review_item = ReviewQueueItem(
        session_id=session_id,
        tenant_id="tenant_a",
        reason="score_flagged_for_human_review",
        created_by="reviewer_1",
    )

    export_run_id = uuid4()
    persist_scored_result(session_id, score, report=report)
    scoring_repository.save_review_item(review_item)
    scoring_repository.save_export_run(export_run_id, session_id)

    fetched_score = scoring_repository.get_score(session_id)
    assert fetched_score is not None
    assert fetched_score.confidence == score.confidence
    assert fetched_score.evaluator_conformance.status == "valid"
    assert fetched_score.evaluator_conformance.dimension_outputs_valid == 1
    assert fetched_score.trigger_evidence["low_confidence"][0].detail == "Repository roundtrip retains trigger evidence."

    fetched_report = scoring_repository.get_report(session_id)
    assert fetched_report is not None
    assert fetched_report.interpretation.summary == "Strong evidence reasoning."
    assert fetched_report.score_result.evaluator_conformance.schema_valid is True

    fetched_run = scoring_repository.get_export_run(export_run_id)
    assert fetched_run is not None
    assert fetched_run["session_id"] == str(session_id)
