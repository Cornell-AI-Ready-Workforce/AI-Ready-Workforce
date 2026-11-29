"""L539: candidate run surfaces refuse a session whose served score has a protocol other than steps_v1."""

import csv
import io
from uuid import UUID

import pytest
from helpers import create_frozen_session, create_two_attempt_candidate_workspace_family, persist_scored_result, steps_score
from retired_rows import column_value, detail, freeze_retired_protocol, store_retired_score

from app.models.jobs import JobRunModel
from app.repositories.runtime import session_repository
from app.schemas.contracts import InterpretationRequest
from app.schemas.score_protocols import ScoringProtocolRetiredError
from app.services import jobs
from app.services.candidate_debrief_summary import CANDIDATE_DEBRIEF_SUMMARY_JOB_TYPE, fail_retired_summary_job
from app.services.interpretation_views import create_interpretation_view, get_interpretation_view
from app.services.job_errors import job_error_code, job_error_detail
from session_fixture_writes import save_session_in_status

# Shared protocol classification is pinned on all values in test_retired_scoring_protocols.
CONSUMER_PROTOCOLS = ("moves_v1", None)


# A session with no score row, apart from the stored kinds.
NO_ROW = "no_row"


def _launched_task1(client, admin_headers, *, status, condition="ai_feedback"):
    family = create_two_attempt_candidate_workspace_family()
    run = client.post("/v1/assessment-runs", headers=admin_headers, json={
        "title": "Retired run", "task_family_id": str(family.id),
        "policy": {"condition_assignment": "fixed", "feedback_condition": condition, "improvement_bonus": True},
    }).json()
    participant = client.post(f"/v1/assessment-runs/{run['id']}/participants", headers=admin_headers, json={
        "participant_label": "Retired Candidate", "participant_email": "retired@example.test",
    }).json()
    launch = client.post("/v1/assessment-launch", json={"token": participant["start_url"].split("token=", 1)[1]}).json()
    session = session_repository.get_session(UUID(launch["session_id"]))
    save_session_in_status(session.model_copy(update={"status": status}))
    return run, session.id, {"Authorization": f"Bearer {launch['access_token']}"}


@pytest.fixture(params=CONSUMER_PROTOCOLS)
def retired_run(request, client, admin_headers):
    run, session_id, headers = _launched_task1(client, admin_headers, status="scored")
    store_retired_score(session_id, protocol=request.param)
    return {"run_id": run["id"], "session_id": session_id, "headers": headers, "protocol": request.param}


def _assert_retired(response, expected):
    assert response.status_code == 409, response.text
    assert (response.json()["error_code"], response.json()["detail"]) == ("scoring_protocol_retired", expected)


def _assert_pages_refuse(client, session_id, headers, expected):
    base = f"/v1/assessment-sessions/{session_id}"
    for path in ("debrief", "self-assessment", "self-reflection"):
        _assert_retired(client.get(f"{base}/{path}", headers=headers), expected)
    _assert_retired(client.post(f"{base}/self-assessment", headers=headers, json={"rating": 3, "comment": None}), expected)
    _assert_retired(client.post(f"{base}/self-reflection", headers=headers,
                                json={"did_well": "x" * 100, "improve_next": "y" * 100}), expected)
    written = {event["event_type"] for event in session_repository.list_events(session_id)}
    assert not written & {"self_assessment_submitted", "self_reflection_submitted"}


def test_candidate_pages_answer_409_and_write_nothing(client, retired_run):
    _assert_pages_refuse(client, retired_run["session_id"], retired_run["headers"], detail(retired_run["protocol"]))


@pytest.mark.parametrize("protocol", CONSUMER_PROTOCOLS)
# The control arm withholds Task 1 feedback; its debrief still answers the final state, not feedback_withheld.
@pytest.mark.parametrize("condition", ["ai_feedback", "self_reflection"])
def test_candidate_pages_refuse_a_submitted_session_frozen_on_a_retired_protocol(client, admin_headers, condition, protocol):
    """Its score job fails before it stores a score, so the pages answer the final state, not a pending one."""
    _, session_id, headers = _launched_task1(client, admin_headers, status="submitted", condition=condition)
    freeze_retired_protocol(session_id, protocol=protocol)
    _assert_pages_refuse(client, session_id, headers, detail(protocol, dump=True))


def test_dashboard_and_csv_rows_keep_non_score_columns(client, admin_headers, retired_run):
    dashboard = client.get(f"/v1/assessment-runs/{retired_run['run_id']}", headers=admin_headers)
    assert dashboard.status_code == 200, dashboard.text
    row = next(row for row in dashboard.json()["participants"] if row["session_id"] == str(retired_run["session_id"]))
    assert row["score_status"] == "scoring_protocol_retired"
    assert (row["overall_score"], row["needs_human_review"]) == (None, None)
    assert row["scored_at"] is not None
    export = client.get(f"/v1/assessment-runs/{retired_run['run_id']}/export.csv", headers=admin_headers)
    assert export.status_code == 200, export.text
    cells = next(row for row in csv.DictReader(io.StringIO(export.text)) if row["session_id"] == str(retired_run["session_id"]))
    assert (cells["score_status"], cells["bonus_status"], cells["scoring_protocol"]) == (
        "scoring_protocol_retired", "scoring_protocol_retired", column_value(retired_run["protocol"]))
    assert (cells["score_available"], cells["scored_at"]) == ("false", "")
    assert not any(cells[key] for key in cells if key.endswith(("_score", "_level")))


@pytest.mark.parametrize("protocol", CONSUMER_PROTOCOLS)
def test_interpretation_views_refuse_a_retired_row(client, admin_headers, protocol):
    session = create_frozen_session(status="scored")
    # The retired row brings its own report, so the steps row stores none.
    persist_scored_result(session.id, steps_score(session.id))
    view = create_interpretation_view(session.id, InterpretationRequest(), tenant_id="tenant_a")
    store_retired_score(session.id, protocol=protocol)
    for read in (lambda: create_interpretation_view(session.id, InterpretationRequest(), tenant_id="tenant_a"),
                 lambda: get_interpretation_view(session.id, view.view_id)):
        with pytest.raises(ScoringProtocolRetiredError, match=f"^{detail(protocol)}$"):
            read()
    _assert_retired(client.get(f"/v1/reports/{session.id}/interpretations/{view.view_id}", headers=admin_headers),
                    detail(protocol))


@pytest.mark.parametrize("protocol", [*CONSUMER_PROTOCOLS, NO_ROW])
def test_a_stored_summary_job_fails_permanently_naming_the_protocol(client, protocol):
    session = create_frozen_session(status="scored")
    if protocol != NO_ROW:
        store_retired_score(session.id, protocol=protocol)
    job = JobRunModel(tenant_id="tenant_a", job_type=CANDIDATE_DEBRIEF_SUMMARY_JOB_TYPE, target_type="session",
                      target_id=str(session.id), request_payload={"session_id": str(session.id)})
    with pytest.raises(ValueError) as raised:
        fail_retired_summary_job(job)
    # A session without a retired row names no stored protocol: unset.
    assert str(raised.value) == ("scoring_protocol_retired:unset" if protocol == NO_ROW else detail(protocol))
    assert job_error_code(raised.value) == "scoring_protocol_retired"
    code = jobs._classify_error(raised.value)
    assert code == "validation_error"
    assert jobs._is_permanent_job_error(job.job_type, code, job_error_detail(raised.value)) is True
