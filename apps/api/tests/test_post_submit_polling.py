from datetime import timedelta
from uuid import UUID, uuid4
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import event, update

from app.core.security import issue_access_token
from app.db.session import engine
from app.db.router import get_session_for_tenant
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
)
from app.models.jobs import (
    JobRunModel,
)
from app.models.organizations import (
    OrganizationModel,
)
from app.models.entities import (
    ReportModel,
    ScoreResultModel,
    ScoreRunModel,
)
from app.core import assessment_runs_common as clock
from app.services import assessment_runs_records as rows
from app.services.org_directory import ensure_organization
from app.repositories.runtime import session_repository
from helpers import submit_self_assessment
from test_self_reflection import _launch_condition_session, _score, _set_status
from assessment_run_helpers import freeze_run_time


@pytest.fixture
def submitted(client, admin_headers, monkeypatch):
    context = _launch_condition_session(client, admin_headers, monkeypatch, feedback_condition="ai_feedback")
    _set_status(context["session_id"])
    job_id = str(uuid4())
    with get_session_for_tenant("tenant_a") as db:
        db.add(JobRunModel(id=job_id, tenant_id="tenant_a", created_by="candidate_1", job_type="score",
                          target_type="session", target_id=context["session_id"], status="pending", request_payload={}))
        db.commit()
    context["job_id"] = job_id
    return context


def _url(context, endpoint):
    prefix = "sessions" if endpoint == "scoring-job" else "assessment-sessions"
    return f"/v1/{prefix}/{context['session_id']}/{endpoint}"


def _ready(client, context):
    submit_self_assessment(client, context["session_id"], context["headers"])
    _score(context["session_id"])
    # The first read records report access and provisions the next attempt.
    response = client.get(_url(context, "debrief"), headers=context["headers"])
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("endpoint", ["debrief", "scoring-job", "self-assessment"])
def test_post_submit_304_avoids_full_rows(client, submitted, endpoint):
    if endpoint == "debrief":
        _ready(client, submitted)
    url = _url(submitted, endpoint)
    first = client.get(url, headers=submitted["headers"])
    assert first.status_code == 200, first.text
    tag = first.headers["etag"]
    statements = []

    def count(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        response = client.get(url, headers={**submitted["headers"], "If-None-Match": f'"old", W/{tag}'})
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert response.status_code == 304, response.text
    assert response.content == b""
    assert response.headers["etag"] == tag
    assert response.headers["cache-control"] == "private, no-cache"
    assert len(statements) <= 8, statements
    for body_column in ("sessions.instrument_snapshot", "sessions.final_response", "event_logs.payload",
                        "reports.payload", "score_results.session_record", "job_runs.result_payload"):
        assert not any(body_column in statement for statement in statements), body_column


@pytest.mark.parametrize("endpoint", ["debrief", "scoring-job", "self-assessment"])
def test_post_submit_body_reads_fingerprint_once(client, submitted, monkeypatch, endpoint):
    from app.api import post_submit_poll

    if endpoint == "debrief":
        _ready(client, submitted)
    statements = []
    original = post_submit_poll.post_submit_poll_version

    def count(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    def measured_version(*args, **kwargs):
        event.listen(engine, "before_cursor_execute", count)
        try:
            return original(*args, **kwargs)
        finally:
            event.remove(engine, "before_cursor_execute", count)

    monkeypatch.setattr(post_submit_poll, "post_submit_poll_version", measured_version)
    response = client.get(_url(submitted, endpoint), headers=submitted["headers"])
    assert response.status_code == 200, response.text
    # One tenant transaction, three fingerprint reads, and the shared registry
    # read for debrief. The body must not repeat this work to set its ETag.
    assert len(statements) == (5 if endpoint == "debrief" else 4), statements
    assert response.headers["cache-control"] == "private, no-cache"
    assert client.get(_url(submitted, endpoint), headers={
        **submitted["headers"], "If-None-Match": response.headers["etag"],
    }).status_code == 304


def test_completion_registry_does_not_use_isolated_poll_session(client, submitted):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.repositories.org_study_completion import org_study_completion

    with get_session_for_tenant("tenant_a") as db:
        org = db.get(OrganizationModel, "tenant_a")
        org.study_entry_run_id = submitted["run_id"]
        org.study_completion_code = "SHARED-CODE"
        db.commit()
    isolated = create_engine("sqlite:///:memory:")
    try:
        # An isolated data plane has no authoritative organization registry.
        with Session(isolated) as db:
            assert org_study_completion("tenant_a", submitted["run_id"], db=db) == (None, "SHARED-CODE")
            assert org_study_completion("tenant_a", str(uuid4()), db=db) is None
    finally:
        isolated.dispose()


@pytest.mark.parametrize("endpoint", ["debrief", "scoring-job", "self-assessment"])
def test_post_submit_etag_cannot_bypass_access(client, submitted, endpoint):
    if endpoint == "debrief":
        _ready(client, submitted)
    url = _url(submitted, endpoint)
    tag = client.get(url, headers=submitted["headers"]).headers["etag"]
    for tenant, candidate in (("tenant_b", "candidate_1"), ("tenant_a", "another_candidate")):
        ensure_organization(tenant)
        token = issue_access_token(role="candidate", user_id=candidate, organization_id=tenant).access_token
        for validator in (tag, "*"):
            response = client.get(url, headers={"Authorization": f"Bearer {token}", "If-None-Match": validator})
            assert response.status_code == 404, response.text
    session = session_repository.get_session(submitted["session_id"])
    session_repository.save_session(session.model_copy(update={"status": "void"}))
    assert client.get(url, headers={**submitted["headers"], "If-None-Match": tag}).status_code == 410


def test_scoring_job_etag_tracks_status_stage_and_replacement(client, submitted):
    url = _url(submitted, "scoring-job")
    previous = client.get(url, headers=submitted["headers"])
    for changes in ({"status": "running"}, {"result_payload": {"stage": "summarizing"}},
                    {"status": "failed_permanent", "error_code": "internal_error"}):
        with get_session_for_tenant("tenant_a") as db:
            db.execute(update(JobRunModel).where(JobRunModel.id == submitted["job_id"]).values(**changes))
            db.commit()
        changed = client.get(url, headers={**submitted["headers"], "If-None-Match": previous.headers["etag"]})
        assert changed.status_code == 200, changed.text
        assert changed.headers["etag"] != previous.headers["etag"]
        assert changed.json() != previous.json()
        previous = changed
    with get_session_for_tenant("tenant_a") as db:
        db.add(JobRunModel(id=str(uuid4()), tenant_id="tenant_a", created_by="candidate_1", job_type="score",
                          target_type="session", target_id=submitted["session_id"], status="pending", request_payload={}))
        db.commit()
    changed = client.get(url, headers={**submitted["headers"], "If-None-Match": previous.headers["etag"]})
    assert changed.status_code == 200
    assert changed.headers["etag"] != previous.headers["etag"]
    assert changed.json()["job_id"] != previous.json()["job_id"]


@pytest.mark.parametrize("endpoint", ["self-assessment", "scoring-job"])
def test_self_assessment_etag_tracks_saved_state(client, submitted, endpoint):
    url = _url(submitted, endpoint)
    before = client.get(url, headers=submitted["headers"])
    submit_self_assessment(client, submitted["session_id"], submitted["headers"])
    after = client.get(url, headers={**submitted["headers"], "If-None-Match": before.headers["etag"]})
    assert after.status_code == 200
    assert after.headers["etag"] != before.headers["etag"]
    status = after if endpoint == "self-assessment" else client.get(_url(submitted, "self-assessment"), headers=submitted["headers"])
    assert status.json()["recorded"] is not None
    assert status.json()["required"] is False


def test_scoring_job_etag_tracks_publication_after_completion(client, submitted):
    with get_session_for_tenant("tenant_a") as db:
        db.execute(update(JobRunModel).where(JobRunModel.id == submitted["job_id"]).values(status="completed"))
        db.commit()
    assert client.get(_url(submitted, "debrief"), headers=submitted["headers"]).status_code == 409
    url = _url(submitted, "scoring-job")
    previous = client.get(url, headers=submitted["headers"])
    assert previous.json()["status"] == "completed"
    _score(submitted["session_id"])
    # Publication and later corrections can change each input independently.
    for model, changes in (
        (None, {}),
        (ReportModel, {"projection_version": "updated"}),
        (ScoreResultModel, {"overall_score": 0.8}),
        (ScoreRunModel, {"status": "failed"}),
    ):
        if model is not None:
            with get_session_for_tenant("tenant_a") as db:
                db.execute(update(model).where(model.session_id == submitted["session_id"]).values(**changes))
                db.commit()
        changed = client.get(url, headers={**submitted["headers"], "If-None-Match": previous.headers["etag"]})
        assert changed.status_code == 200, changed.text
        assert changed.headers["etag"] != previous.headers["etag"]
        assert changed.json() == previous.json()
        assert client.get(url, headers={**submitted["headers"], "If-None-Match": changed.headers["etag"]}).status_code == 304
        previous = changed


def test_pending_debrief_skips_version_aggregation(client, submitted):
    from app.repositories.post_submit_poll import post_submit_poll_version

    statements = []

    def count(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        version = post_submit_poll_version(submitted["session_id"], tenant_id="tenant_a", candidate_id=None, endpoint="debrief")
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert version is None
    assert len(statements) == 1, statements


@pytest.mark.parametrize("change", ["run", "preferred_job", "preferred_job_stage"])
def test_scoring_job_etag_tracks_pending_reflection_inputs(client, submitted, change):
    participant = rows._find_participant_by_session(UUID(submitted["session_id"]), tenant_id="tenant_a")
    replacement_id = str(uuid4())
    with get_session_for_tenant("tenant_a") as db:
        db.add(JobRunModel(id=replacement_id, tenant_id="tenant_a", created_by="candidate_1", job_type="score",
                          target_type="session", target_id=submitted["session_id"], status="running", request_payload={}))
        row = db.get(AssessmentParticipantModel, participant["id"])
        row.score_job_id = submitted["job_id"]
        db.commit()
    url = _url(submitted, "scoring-job")
    before = client.get(url, headers=submitted["headers"])
    with get_session_for_tenant("tenant_a") as db:
        if change == "run":
            row = db.get(AssessmentRunModel, submitted["run_id"])
            row.attempt_keys = row.attempt_keys[:1]
        elif change == "preferred_job":
            row = db.get(AssessmentParticipantModel, participant["id"])
            row.score_job_id = replacement_id
        else:
            row = db.get(JobRunModel, submitted["job_id"])
            row.result_payload = {"stage": "summarizing"}
        db.commit()
    after = client.get(url, headers={**submitted["headers"], "If-None-Match": before.headers["etag"]})
    assert after.status_code == 200, after.text
    assert after.headers["etag"] != before.headers["etag"]
    assert after.json() == before.json()


def test_missing_poll_version_skips_recheck(client, submitted, monkeypatch):
    from app.api import post_submit_poll

    reads = []

    def read_once(*args):
        reads.append(args)
        assert len(reads) == 1, "a missing version must not be read again"
        return None

    with monkeypatch.context() as patch:
        patch.setattr(post_submit_poll, "read_poll_version", read_once)
        patch.setattr("app.api.v1.endpoints.sessions.read_poll_version", read_once)
        first = client.get(_url(submitted, "scoring-job"), headers=submitted["headers"])
    assert first.status_code == 200, first.text
    assert first.headers["cache-control"] == "private, no-cache"
    second = client.get(_url(submitted, "scoring-job"), headers={**submitted["headers"], "If-None-Match": first.headers["etag"]})
    assert second.status_code == 200
    assert second.headers["etag"] != first.headers["etag"]


def test_self_assessment_etag_tracks_opened_report(client, submitted):
    url = _url(submitted, "self-assessment")
    before = client.get(url, headers=submitted["headers"])
    participant = rows._find_participant_by_session(UUID(submitted["session_id"]), tenant_id="tenant_a")
    rows._update_active_participant(UUID(participant["id"]), tenant_id="tenant_a",
        updates={"debrief_viewed_at": clock._now()})
    after = client.get(url, headers={**submitted["headers"], "If-None-Match": before.headers["etag"]})
    assert after.status_code == 200
    assert after.headers["etag"] != before.headers["etag"]
    assert after.json()["required"] is False
    assert after.json()["recorded"] is None


def test_pending_debrief_answers_409_without_an_etag(client, submitted):
    url = _url(submitted, "debrief")
    pending = client.get(url, headers={**submitted["headers"], "If-None-Match": "*"})
    assert pending.status_code == 409
    assert "etag" not in pending.headers


def test_debrief_etag_tracks_completion_settings_and_survey_exit(client, submitted, monkeypatch):
    from app.core.config import get_settings

    _ready(client, submitted)
    participant = rows._find_participant_by_session(UUID(submitted["session_id"]), tenant_id="tenant_a")
    with get_session_for_tenant("tenant_a") as db:
        row = db.get(AssessmentParticipantModel, participant["id"])
        row.attempt_role = "final_memo"
        row.attempt_index = 2
        org = db.get(OrganizationModel, "tenant_a")
        org.study_entry_run_id = str(uuid4())
        org.study_completion_code = "ORG-CODE"
        org.study_completion_redirect_url = None
        db.commit()
    session = session_repository.get_session(submitted["session_id"])
    session_repository.save_session(session.model_copy(update={"policy": {**session.policy, "panel_study": True}}))
    session_repository.append_events(submitted["session_id"], [{
        "event_type": "feedback_reaction_submitted", "payload": {"usefulness": "very"},
    }], producer="session_ingest")
    settings = get_settings()
    for field in ("study_entry_run_id", "study_completion_redirect_url", "study_completion_code"):
        monkeypatch.setattr(settings, field, None)
    url = _url(submitted, "debrief")
    previous = client.get(url, headers=submitted["headers"])
    assert previous.status_code == 200, previous.text
    minted_code = previous.json()["completion_code"]
    # Each setting can change the terminal exit without a tenant-row write.
    for source, field, value, expected_code, expected_url in (
        ("org", "study_entry_run_id", submitted["run_id"], "ORG-CODE", None),
        ("org", "study_completion_code", "ORG-UPDATED", "ORG-UPDATED", None),
        ("org", "study_completion_redirect_url", "https://survey.example.test/org", None, "https://survey.example.test/org"),
        ("org", "study_entry_run_id", None, minted_code, None),
        ("settings", "study_completion_code", "ENV-CODE", minted_code, None),
        ("settings", "study_entry_run_id", submitted["run_id"], "ENV-CODE", None),
        ("settings", "study_completion_code", "ENV-UPDATED", "ENV-UPDATED", None),
        ("settings", "study_completion_redirect_url", "https://survey.example.test/env", None, "https://survey.example.test/env"),
    ):
        if source == "org":
            with get_session_for_tenant("tenant_a") as db:
                db.execute(update(OrganizationModel).where(OrganizationModel.id == "tenant_a").values(**{field: value}))
                db.commit()
        else:
            monkeypatch.setattr(settings, field, value)
        changed = client.get(url, headers={**submitted["headers"], "If-None-Match": previous.headers["etag"]})
        assert changed.status_code == 200, (source, field, changed.text)
        assert changed.headers["etag"] != previous.headers["etag"]
        assert changed.json()["completion_code"] == expected_code
        redirect = changed.json()["completion_redirect_url"]
        if expected_url is None:
            assert redirect is None
        else:
            parts = urlsplit(redirect)
            assert f"{parts.scheme}://{parts.netloc}{parts.path}" == expected_url
            assert parse_qs(parts.query)["platformSessionId"] == [submitted["session_id"]]
        previous = changed


@pytest.mark.parametrize("change", ["participant", "run", "next_attempt", "revocation"])
def test_debrief_etag_tracks_participant_and_run_inputs(client, submitted, change):
    from helpers import create_frozen_session

    _ready(client, submitted)
    url = _url(submitted, "debrief")
    before = client.get(url, headers=submitted["headers"])
    participant = rows._find_participant_by_session(UUID(submitted["session_id"]), tenant_id="tenant_a")
    with get_session_for_tenant("tenant_a") as db:
        if change == "run":
            row = db.get(AssessmentRunModel, participant["run_id"])
            row.attempt_keys = row.attempt_keys[:1]
        elif change == "next_attempt":
            next_session = create_frozen_session(status="submitted")
            row = db.get(AssessmentParticipantModel, participant["launch_metadata"]["next_attempt_participant_id"])
            row.session_id = str(next_session.id)
        else:
            row = db.get(AssessmentParticipantModel, participant["id"])
            if change == "revocation":
                row.revoked_at = clock._now()
            else:
                row.participant_label = "Changed synthetic label"
        db.commit()
    after = client.get(url, headers={**submitted["headers"], "If-None-Match": before.headers["etag"]})
    if change == "revocation":
        assert after.status_code == 410
        assert "etag" not in after.headers
    else:
        assert after.status_code == 200, after.text
        assert after.headers["etag"] != before.headers["etag"]
        field = {"participant": "participant_label", "run": "next_attempt_start_url", "next_attempt": "next_attempt_session_id"}[change]
        assert after.json()[field] != before.json()[field]


def test_scoring_job_etag_is_scoped_to_the_authorized_principal(client, submitted, admin_headers):
    url = _url(submitted, "scoring-job")
    candidate = client.get(url, headers=submitted["headers"])
    staff = client.get(url, headers={**admin_headers, "If-None-Match": candidate.headers["etag"]})
    assert staff.status_code == 200
    assert staff.headers["etag"] != candidate.headers["etag"]
    assert "request_id" not in candidate.json()
    assert "request_id" in staff.json()


@pytest.mark.parametrize("endpoint", ["debrief", "scoring-job", "self-assessment"])
def test_post_submit_concurrent_write_cannot_validate_old_body(client, submitted, monkeypatch, endpoint):
    from app.api.v1.endpoints import assessment_runs as assessment_routes, sessions

    if endpoint == "debrief":
        _ready(client, submitted)
    owner, method = {
        "debrief": (assessment_routes, "get_assessment_debrief"),
        "scoring-job": (sessions, "get_latest_job_for_target"),
        "self-assessment": (assessment_routes, "get_self_assessment_status"),
    }[endpoint]
    original = getattr(owner, method)

    def read_then_change(*args, **kwargs):
        body = original(*args, **kwargs)
        session = session_repository.get_session(submitted["session_id"])
        session_repository.save_session(session.model_copy(update={"status": "scored"}))
        return body

    with monkeypatch.context() as patch:
        patch.setattr(owner, method, read_then_change)
        first = client.get(_url(submitted, endpoint), headers=submitted["headers"])
    assert first.status_code == 200, first.text
    second = client.get(_url(submitted, endpoint), headers={**submitted["headers"], "If-None-Match": first.headers["etag"]})
    assert second.status_code == 200, second.text
    assert second.headers["etag"] != first.headers["etag"]


def test_debrief_etag_tracks_report_reaction_and_journey_deadline(client, submitted, monkeypatch):
    _ready(client, submitted)
    url = _url(submitted, "debrief")
    previous = client.get(url, headers=submitted["headers"])
    _score(submitted["session_id"], levels={"description": 5, "delegation": 4, "discernment": 2, "diligence": 5})
    changed = client.get(url, headers={**submitted["headers"], "If-None-Match": previous.headers["etag"]})
    assert changed.status_code == 200
    assert changed.headers["etag"] != previous.headers["etag"]
    # The first served feedback is the debrief body; a new served result changes only the etag.
    assert changed.json() == previous.json()
    previous = client.get(url, headers=submitted["headers"])
    session_repository.append_events(submitted["session_id"], [{
        "event_type": "feedback_reaction_submitted", "payload": {"usefulness": "very"},
    }], producer="session_ingest")
    changed = client.get(url, headers={**submitted["headers"], "If-None-Match": previous.headers["etag"]})
    assert changed.status_code == 200
    assert changed.headers["etag"] != previous.headers["etag"]
    assert changed.json()["feedback_reaction_recorded"] is True
    previous = client.get(url, headers=submitted["headers"])
    participant = rows._find_participant_by_session(UUID(submitted["session_id"]), tenant_id="tenant_a")
    assert previous.json()["next_attempt_start_url"]
    deadline = clock._parse_datetime(participant["launched_at"]) + timedelta(hours=24)
    freeze_run_time(monkeypatch, lambda: deadline)
    changed = client.get(url, headers={**submitted["headers"], "If-None-Match": previous.headers["etag"]})
    assert changed.status_code == 200
    assert changed.headers["etag"] != previous.headers["etag"]
    assert changed.json()["next_attempt_start_url"] is None
