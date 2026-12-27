"""Post-submit version reads remain invisible under another tenant's RLS."""
from datetime import datetime, timezone
from functools import partial

import pytest
from sqlalchemy import delete, update
from uuid import uuid4

from app.core.principal_context import PrincipalContext, with_principal
from app.models.assessments import AssessmentParticipantModel, AssessmentRunModel
from app.models.organizations import OrganizationModel
from app.models.entities import ReportModel, ScoreRunModel
from app.models.sessions import SessionModel
from app.models.workspace import CandidateWorkspaceMessageModel
from app.repositories import post_submit_poll
from app.repositories.sql_store import SQLStore
from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_event, _seed_session
from tests_tenancy_postgres.test_score_history_append_only import _result_values

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.mark.parametrize("endpoint", ["debrief", "scoring-job", "self-assessment", "feedback-chat"])
def test_post_submit_versions_obey_principal_and_claimed_tenant(owner_engine, runtime_engine, monkeypatch, endpoint, request):
    from app.repositories import org_study_completion

    target, other = f"tenant_post_submit_target_{endpoint}", f"tenant_post_submit_other_{endpoint}"

    def clear_organizations():
        # These registry-only fixtures must not enter later global exports.
        with _factory(owner_engine).begin() as db:
            db.execute(delete(OrganizationModel).where(OrganizationModel.id.in_([target, other])))

    request.addfinalizer(clear_organizations)
    session_id = _seed_session(owner_engine, target)
    other_session_id = _seed_session(owner_engine, other)
    target_run, other_run = str(uuid4()), str(uuid4())
    with _factory(owner_engine)() as db:
        for tenant, sid, run_id in ((target, session_id, target_run), (other, other_session_id, other_run)):
            db.add(OrganizationModel(id=tenant, slug=tenant.replace("_", "-"), name="Synthetic",
                study_entry_run_id=run_id, study_completion_code=tenant))
            session = db.get(SessionModel, sid)
            db.add(AssessmentRunModel(id=run_id, organization_id=tenant, task_family_id=session.task_family_id,
                title="Synthetic", status="active"))
        db.flush()
        db.execute(update(SessionModel).where(SessionModel.id == session_id).values(
            status="submitted", candidate_id="cand", policy={"source_session_id": other_session_id}))
        session = db.get(SessionModel, session_id)
        db.add(AssessmentParticipantModel(id=str(uuid4()), organization_id=target, session_id=session_id, run_id=target_run,
            task_family_id=session.task_family_id, participant_label="Synthetic", participant_email="synthetic@example.test",
            launch_token_hash=uuid4().hex))
        db.add(ReportModel(session_id=session_id, tenant_id=target, payload={"score_result": {"id": str(uuid4())}}))
        db.commit()
    monkeypatch.setattr(post_submit_poll, "get_session_for_tenant", lambda tenant_id: _factory(runtime_engine)())
    monkeypatch.setattr(org_study_completion, "SessionLocal", _factory(runtime_engine))
    read_version = partial(post_submit_poll.post_submit_poll_version, session_id, endpoint=endpoint,
                           pending_reply_cutoff=datetime.now(timezone.utc))
    with with_principal(PrincipalContext(tenant_id=target, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        version = read_version(tenant_id=target, candidate_id="cand")
        assert version is not None
        # Even a foreign source-session reference must not observe publication
        # or event changes in another tenant's operational rows.
        run_id = str(uuid4())
        with _factory(owner_engine)() as db:
            db.execute(update(OrganizationModel).where(OrganizationModel.id == other).values(study_completion_code="changed"))
            db.execute(update(AssessmentRunModel).where(AssessmentRunModel.id == other_run).values(status="closed"))
            db.add(CandidateWorkspaceMessageModel(
                message_id=str(uuid4()), tenant_id=other, session_id=other_session_id,
                role="candidate", body="fixture", seq=1, created_by_actor="candidate",
            ))
            db.add(ScoreRunModel(id=run_id, tenant_id=other, session_id=other_session_id,
                scorer_version="0.2.0", rubric_record_id="r1", rubric_version="1.0", status="running", is_current=False))
            db.commit()
        writer = SQLStore(tenant_session_factory=_factory(owner_engine))
        values = _result_values(writer, other, other_session_id, run_id)
        writer.finalize_score_attempt(tenant_id=other, session_id=other_session_id, run_id=run_id,
            result_values=values, report_payload={"session_id": other_session_id, "score_result": {"id": values["id"], "score_run_id": run_id}},
            scorer_version="0.2.0", model_id_served=None)
        _seed_event(owner_engine, other, other_session_id, 1)
        assert read_version(tenant_id=target, candidate_id="cand") == version
        with _factory(owner_engine).begin() as db:
            db.execute(update(OrganizationModel).where(OrganizationModel.id == target).values(study_completion_code="changed"))
        updated_version = read_version(tenant_id=target, candidate_id="cand")
        assert updated_version is not None
        assert (updated_version != version) is (endpoint == "debrief")
        assert read_version(tenant_id=other, candidate_id="cand") is None
        assert read_version(tenant_id=target, candidate_id="another") is None
    with with_principal(PrincipalContext(tenant_id=other, user_id="cand", actor_type="candidate_session", roles=("candidate",))):
        for claimed_tenant in (other, target):
            assert read_version(tenant_id=claimed_tenant, candidate_id="cand") is None
