"""L539: a stored row of a protocol other than steps_v1 stays in the database, and the score store neither serves nor
saves one."""

from uuid import uuid4

import pytest
from helpers import create_frozen_session, persist_scored_result, steps_score
from retired_rows import column_value, detail, store_retired_score

from app.repositories.runtime import scoring_repository
from app.schemas.contracts import Interpretation, Report, ScoreResult
from app.schemas.score_protocols import ScoringProtocolRetiredError

# Shared protocol classification is pinned on all values in test_retired_scoring_protocols.
CONSUMER_PROTOCOLS = ("moves_v1", None)


@pytest.fixture(params=CONSUMER_PROTOCOLS)
def retired(client, request):
    session = create_frozen_session(status="scored")
    result_id = store_retired_score(session.id, protocol=request.param)
    return session, result_id, request.param


def test_score_reads_refuse_a_stored_retired_row(retired):
    session, result_id, protocol = retired
    # The score reads name the score_results column; the report read names its embedded score dump.
    for read, dump in (
        (lambda: scoring_repository.get_score(session.id), False),
        (lambda: scoring_repository.get_report(session.id), True),
        (lambda: scoring_repository.get_score_for_run(session.id, scoring_repository_run(result_id)), False),
    ):
        with pytest.raises(ScoringProtocolRetiredError) as error:
            read()
        assert str(error.value) == detail(protocol, dump=dump)


def scoring_repository_run(result_id):
    from app.db.session import SessionLocal
    from app.models.entities import ScoreResultModel

    with SessionLocal() as db:
        return db.get(ScoreResultModel, result_id).score_run_id


def test_a_serving_summary_of_a_retired_row_holds_no_score(retired):
    session, result_id, protocol = retired
    summary = scoring_repository.get_reports([session.id], tenant_id="tenant_a")[session.id].score_result
    assert (str(summary.id), summary.scoring_protocol, summary.retired) == (result_id, column_value(protocol), True)
    assert (summary.overall_score, summary.needs_human_review, summary.trigger_codes) == (None, None, None)


@pytest.mark.parametrize("protocol", CONSUMER_PROTOCOLS)
def test_the_score_store_refuses_to_save_a_retired_result(client, protocol):
    session = create_frozen_session(status="scored")
    # ScoreResult validation itself refuses a retired protocol, so build the object without it.
    score = ScoreResult.model_construct(session_id=session.id, score_run_id=uuid4(), scoring_protocol=protocol,
                                        objective_metrics={}, overall_score=0.5, dimension_scores={}, confidence=0.5,
                                        needs_human_review=False, trigger_codes=[])
    report = Report.model_construct(session_id=session.id, score_result=score, interpretation=Interpretation(summary="New."))
    writes = (
        lambda: scoring_repository.save_score(score),
        lambda: scoring_repository.save_report(report),
        lambda: scoring_repository.finalize_score_attempt(
            tenant_id="tenant_a", session_id=session.id, run_id=str(score.score_run_id), score_result=score,
            report=report, scorer_version="1.0.0", model_id_served=None),
    )
    for write in writes:
        with pytest.raises(ScoringProtocolRetiredError, match=f"^{detail(protocol, dump=True)}$"):
            write()
    assert scoring_repository.get_score(session.id) is None


@pytest.mark.parametrize("path", ["/v1/reports/{sid}", "/v1/reports/{sid}/summary"])
def test_report_endpoints_answer_409_for_a_retired_row(client, admin_headers, retired, path):
    session, _, protocol = retired
    response = client.get(path.format(sid=session.id), headers=admin_headers)
    assert response.status_code == 409
    assert response.json()["error_code"] == "scoring_protocol_retired"
    assert response.json()["detail"] == detail(protocol, dump=True)


def test_a_steps_v1_row_still_serves(client, admin_headers):
    session = create_frozen_session(status="scored")
    score = steps_score(session.id)
    saved = persist_scored_result(session.id, score, report=Report(
        session_id=session.id, score_result=score, interpretation=Interpretation(summary="Steps.")))
    assert scoring_repository.get_score(session.id) == saved
    assert client.get(f"/v1/reports/{session.id}", headers=admin_headers).status_code == 200
    summary = scoring_repository.get_reports([session.id], tenant_id="tenant_a")[session.id].score_result
    assert (summary.scoring_protocol, summary.retired, summary.overall_score) == ("steps_v1", False, 0.7)


def test_a_human_review_over_a_retired_row_is_refused_before_the_write(client, admin_headers, retired):
    session, _, protocol = retired
    response = client.put(f"/v1/reports/{session.id}/human-review", headers=admin_headers,
                          json={"notes_markdown": "Checked."})
    assert (response.status_code, response.json()["error_code"]) == (409, "scoring_protocol_retired")
    assert client.get(f"/v1/reports/{session.id}/human-review", headers=admin_headers).json()["notes_markdown"] is None
