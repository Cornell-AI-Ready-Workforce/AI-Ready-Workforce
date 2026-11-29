"""steps_records reads, and the steps serve fence locks, one tenant's rows through the runtime role."""

import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _run(script, runtime_role_url):
    """Run the script in a fresh interpreter whose database role has no BYPASSRLS."""
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_DATABASE_OWNER_URL": "",
        "AIW_SKIP_STARTUP_PROBE": "false",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "AIW_MODEL_PROVIDER": "smoke",
        "LITELLM_MODE": "PRODUCTION",
        "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
        "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests")),
    }
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr


def test_steps_packet_inputs_stay_inside_the_principal_tenant(runtime_role_url):
    script = textwrap.dedent("""
        from datetime import datetime, timezone
        from uuid import UUID, uuid4
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.router import get_session_for_tenant
        from app.models.assessments import AssessmentParticipantModel
        from app.models.entities import FeedbackChatMessageModel, ScoreResultModel, ScoreRunModel
        from app.schemas.contracts import ScoreResult
        from app.services.feedback_instances import serve_feedback_instance
        from app.services.org_directory import ensure_organization
        from app.services.steps_records import StepsRecordsError, steps_packet_inputs
        from helpers import create_frozen_session
        from test_score_protocols import ENGINE_SHA, SCORES, record, steps_result

        home, other = "steps_home_" + uuid4().hex, "steps_other_" + uuid4().hex
        group, now = str(uuid4()), datetime.now(timezone.utc)
        ensure_organization(home)
        ensure_organization(other)

        def principal(tenant):
            return with_principal(PrincipalContext(tenant_id=tenant, user_id="steps_worker", actor_type="staff", roles=("admin",)))

        def seed(tenant, indexes):
            sids = {}
            with principal(tenant):
                for index in indexes:
                    session = create_frozen_session(tenant_id=tenant, candidate_id=f"steps-{index}", status="scored",
                        policy={"raw_content_opt_in": True})
                    sids[index] = str(session.id)
                    with get_session_for_tenant(tenant) as db:
                        db.add(AssessmentParticipantModel(id=str(uuid4()), organization_id=tenant, run_id=None,
                            task_family_id=str(session.task_family_id), is_preview=False, session_id=sids[index],
                            participant_label="Synthetic", participant_email="synthetic@example.test",
                            launch_token_hash=uuid4().hex + uuid4().hex, launch_metadata={}, attempt_group_id=group,
                            attempt_index=index, attempt_role="single", created_at=now, updated_at=now))
                        db.commit()
            return sids

        home_sids = seed(home, (1, 2))
        other_sids = seed(other, (2,))
        run_id = str(uuid4())
        with principal(home), get_session_for_tenant(home) as db:
            db.add(ScoreRunModel(id=run_id, tenant_id=home, session_id=home_sids[1], scorer_version=ENGINE_SHA,
                rubric_record_id="rubric-1", rubric_version="recovery_day_v1", status="completed", is_current=True, mode="live"))
            db.flush()
            db.add(ScoreResultModel(id=str(uuid4()), tenant_id=home, session_id=home_sids[1], score_run_id=run_id,
                scoring_protocol="steps_v1", session_record=record(), scorer_version=ENGINE_SHA, objective_metrics={},
                overall_score=0.7, dimension_scores=SCORES, confidence=0.0, needs_human_review=False,
                rubric_version="recovery_day_v1", task_family_version="1", model_id="synthetic-model", llm_traces=[],
                dimension_evidence={}, trigger_codes=[], trigger_impacts=[]))
            db.add(FeedbackChatMessageModel(id=str(uuid4()), tenant_id=home, session_id=home_sids[1],
                role="assistant", text="PRIVATE_CHAT_TEXT", created_at=now, status="delivered"))
            db.commit()

        with principal(home):
            score = ScoreResult.model_validate(steps_result(session_id=home_sids[1])).model_copy(
                update={"score_run_id": UUID(run_id)})
            section = {"key": "delegation", "did_well": [{"line": "PRIVATE_CARD_TEXT", "quote": None}], "improve": []}
            serve_feedback_instance(session_id=UUID(home_sids[1]), tenant_id=home, score=score, feedback_condition="ai_feedback",
                content={"text": "PRIVATE_CARD_TEXT", "debrief": {"scoring_protocol": "steps_v1", "fluency_sections": [section], "top_tip": None}})
            records, context = steps_packet_inputs(tenant_id=home, session_id=home_sids[2])
        assert (records.session_id, records.task, records.person_key) == (home_sids[2], 2, group)
        assert len(records.sessions) == 1 and context.trace.session_id == home_sids[1]
        assert context.session_record["cards"]["delegation"]["did_well"][0]["line"] == "PRIVATE_CARD_TEXT"
        assert [row["text"] for row in context.feedback_chat_messages] == ["PRIVATE_CHAT_TEXT"]

        def refusal(tenant, **kwargs):
            with principal(tenant):
                try:
                    steps_packet_inputs(**kwargs)
                except StepsRecordsError as error:
                    return str(error)
            raise AssertionError("cross-tenant read succeeded")

        # The other tenant names its own tenant, then the home tenant; RLS and the tenant filter hide both.
        assert refusal(other, tenant_id=other, session_id=home_sids[2]) == "steps_session_participant_missing"
        assert refusal(other, tenant_id=home, session_id=home_sids[2]) == "steps_session_participant_missing"
        # RLS shows the home rows to a home principal; only the tenant filter refuses another tenant_id.
        assert refusal(home, tenant_id=other, session_id=home_sids[2]) == "steps_session_participant_missing"
        # A Task 2 in the other tenant with the same attempt group never reaches the home Task 1.
        assert refusal(other, tenant_id=other, session_id=other_sids[2]) == "steps_task1_session_not_unique"
    """)
    _run(script, runtime_role_url)


def test_steps_task1_cards_stay_inside_the_principal_tenant(runtime_role_url):
    script = textwrap.dedent("""
        from datetime import datetime, timezone
        from uuid import UUID, uuid4
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.router import get_session_for_tenant
        from app.models.assessments import AssessmentParticipantModel
        from app.models.entities import ScoreResultModel, ScoreRunModel
        from app.schemas.contracts import ScoreResult
        from app.services.feedback_instances import first_served_feedback, serve_feedback_instance
        from app.services.org_directory import ensure_organization
        from app.services.raw_content_retention import read_feedback_content
        from app.services.steps_records import StepsRecordsError, _steps_cards_seen, steps_packet_inputs
        from helpers import create_frozen_session
        from test_score_protocols import ENGINE_SHA, SCORES, record, steps_result

        home, other = "cards_home_" + uuid4().hex, "cards_other_" + uuid4().hex
        group, now, run_id = str(uuid4()), datetime.now(timezone.utc), str(uuid4())
        ensure_organization(home)
        ensure_organization(other)

        def principal(tenant):
            return with_principal(PrincipalContext(tenant_id=tenant, user_id="steps_worker", actor_type="staff", roles=("admin",)))

        sids = {}
        with principal(home):
            for index in (1, 2):
                session = create_frozen_session(tenant_id=home, candidate_id="cards", status="scored",
                    policy={"raw_content_opt_in": True})
                sids[index] = str(session.id)
                with get_session_for_tenant(home) as db:
                    db.add(AssessmentParticipantModel(id=str(uuid4()), organization_id=home, run_id=None,
                        task_family_id=str(session.task_family_id), is_preview=False, session_id=sids[index],
                        participant_label="Synthetic", participant_email="synthetic@example.test",
                        launch_token_hash=uuid4().hex + uuid4().hex, launch_metadata={}, attempt_group_id=group,
                        attempt_index=index, attempt_role="single", created_at=now, updated_at=now))
                    db.commit()
            with get_session_for_tenant(home) as db:
                db.add(ScoreRunModel(id=run_id, tenant_id=home, session_id=sids[1], scorer_version=ENGINE_SHA,
                    rubric_record_id="rubric-1", rubric_version="recovery_day_v1", status="completed", is_current=True, mode="live"))
                db.flush()
                db.add(ScoreResultModel(id=str(uuid4()), tenant_id=home, session_id=sids[1], score_run_id=run_id,
                    scoring_protocol="steps_v1", session_record=record(), scorer_version=ENGINE_SHA, objective_metrics={},
                    overall_score=0.7, dimension_scores=SCORES, confidence=0.0, needs_human_review=False,
                    rubric_version="recovery_day_v1", task_family_version="1", model_id="synthetic-model", llm_traces=[],
                    dimension_evidence={}, trigger_codes=[], trigger_impacts=[]))
                db.commit()
            score = ScoreResult.model_validate(steps_result(session_id=sids[1])).model_copy(
                update={"score_run_id": UUID(run_id)})
            section = {"key": "delegation", "did_well": [{"line": "PRIVATE_CARD_LINE", "quote": None}], "improve": []}
            serve_feedback_instance(session_id=UUID(sids[1]), tenant_id=home, score=score, feedback_condition="ai_feedback",
                content={"text": "PRIVATE_CARD_LINE", "debrief": {"scoring_protocol": "steps_v1", "fluency_sections": [section], "top_tip": None}})
            records, context = steps_packet_inputs(tenant_id=home, session_id=sids[2])
        assert context.session_record["cards"]["delegation"]["did_well"][0]["line"] == "PRIVATE_CARD_LINE"

        # The other tenant reads no served row and no retained content, under either tenant id.
        with principal(other):
            for tenant in (other, home):
                assert first_served_feedback(tenant_id=tenant, session_id=UUID(sids[1])) is None
                instance = "00000000-0000-4000-8000-000000000000"
                assert read_feedback_content(tenant_id=tenant, session_id=sids[1], instance_id=instance) is None
                try:
                    _steps_cards_seen(tenant_id=tenant, session_id=sids[1], score_run_id=run_id)
                except StepsRecordsError as error:
                    assert str(error) == "steps_task1_cards_missing"
                else:
                    raise AssertionError("cross-tenant cards read succeeded")
    """)
    _run(script, runtime_role_url)


def test_the_steps_serve_fence_stays_inside_the_principal_tenant(runtime_role_url):
    script = textwrap.dedent("""
        from datetime import datetime, timezone
        from uuid import UUID, uuid4
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.router import get_session_for_tenant
        from app.models.entities import ScoreRunModel
        from app.models.jobs import JobRunModel
        from app.schemas.contracts import ScoreResult
        from app.services.feedback_instances import first_served_feedback
        from app.services.org_directory import ensure_organization
        from app.services.steps_scoring import serve_steps_feedback
        from helpers import create_frozen_session
        from test_score_protocols import ENGINE_SHA, steps_result

        home, other = "fence_home_" + uuid4().hex, "fence_other_" + uuid4().hex
        now = datetime.now(timezone.utc)
        content = {"text": "PRIVATE_CARD_LINE", "debrief": {"scoring_protocol": "steps_v1", "fluency_sections": [], "top_tip": None}}
        ensure_organization(home)
        ensure_organization(other)

        def principal(tenant):
            return with_principal(PrincipalContext(tenant_id=tenant, user_id="steps_worker", actor_type="staff", roles=("admin",)))

        def seed(tenant):
            job_id, run_id = str(uuid4()), str(uuid4())
            with principal(tenant):
                session = create_frozen_session(tenant_id=tenant, candidate_id="fence", status="submitted",
                    policy={"raw_content_opt_in": True})
                with get_session_for_tenant(tenant) as db:
                    db.add(JobRunModel(id=job_id, tenant_id=tenant, created_by="worker", job_type="score",
                        target_type="session", target_id=str(session.id), status="running", request_payload={},
                        attempt_count=1, max_attempts=3, created_at=now, updated_at=now))
                    db.flush()
                    db.add(ScoreRunModel(id=run_id, tenant_id=tenant, session_id=str(session.id), scorer_version=ENGINE_SHA,
                        rubric_record_id="rubric-1", rubric_version="recovery_day_v1", status="completed", is_current=True,
                        mode="live", job_id=job_id, job_attempt=1))
                    db.commit()
                    job = db.get(JobRunModel, job_id)
                    db.expunge(job)
            score = ScoreResult.model_validate(steps_result(session_id=str(session.id))).model_copy(
                update={"score_run_id": UUID(run_id)})
            return session, job, score

        home_session, home_job, home_score = seed(home)
        _other_session, other_job, other_score = seed(other)

        def refusal(tenant, job, score):
            with principal(tenant):
                try:
                    serve_steps_feedback(job, home_session, score, content)
                except RuntimeError as error:
                    return str(error)
            raise AssertionError("cross-tenant serve succeeded")

        # RLS hides the home session row from the other tenant, whichever job it names.
        assert refusal(other, home_job, home_score) == "score_attempt_superseded"
        assert refusal(other, other_job, other_score) == "score_attempt_superseded"
        # A home serve that names the other tenant's job and run finds neither.
        assert refusal(home, other_job, other_score) == "score_attempt_superseded"
        with principal(home):
            assert first_served_feedback(tenant_id=home, session_id=home_session.id) is None
            serve_steps_feedback(home_job, home_session, home_score, content)
            assert first_served_feedback(tenant_id=home, session_id=home_session.id)[0]["score_run_id"] == str(
                home_score.score_run_id)
    """)
    _run(script, runtime_role_url)


def test_steps_chat_record_stays_inside_the_principal_tenant(runtime_role_url):
    script = textwrap.dedent("""
        from datetime import datetime, timezone
        from types import SimpleNamespace
        from uuid import uuid4
        from app.core.principal_context import PrincipalContext, with_principal
        from app.db.router import get_session_for_tenant
        from app.models.assessments import AssessmentParticipantModel
        from app.services import steps_chat
        from app.services.org_directory import ensure_organization
        from helpers import create_frozen_session

        home, other = "chat_home_" + uuid4().hex, "chat_other_" + uuid4().hex
        now = datetime.now(timezone.utc)
        ensure_organization(home)
        ensure_organization(other)

        def principal(tenant):
            return with_principal(PrincipalContext(tenant_id=tenant, user_id="candidate_1", actor_type="candidate_session", roles=("candidate",)))

        with principal(home):
            session = create_frozen_session(tenant_id=home, candidate_id="chat", status="scored")
            sid = str(session.id)
            with get_session_for_tenant(home) as db:
                db.add(AssessmentParticipantModel(id=str(uuid4()), organization_id=home, run_id=None,
                    task_family_id=str(session.task_family_id), is_preview=False, session_id=sid,
                    participant_label="Synthetic", participant_email="synthetic@example.test",
                    launch_token_hash=uuid4().hex + uuid4().hex, launch_metadata={}, attempt_group_id=str(uuid4()),
                    attempt_index=1, attempt_role="single", created_at=now, updated_at=now))
                db.commit()

        def code(principal_tenant, tenant):
            with principal(principal_tenant):
                try:
                    steps_chat.steps_chat_record(SimpleNamespace(), tenant_id=tenant, session_id=sid, served=({}, {}))
                except ValueError as error:
                    return str(error)
            raise AssertionError("steps chat record read returned data")

        def records_read(instrument):
            raise ValueError("records_read")

        # RLS lets the home principal read its records; the stub then stops the chat record.
        steps_chat.resolve_session_binding = records_read
        assert code(home, home) == "records_read"
        # The other tenant names its own tenant, then the home tenant; RLS and the tenant filter hide both.
        assert code(other, other) == "steps_session_participant_missing"
        assert code(other, home) == "steps_session_participant_missing"
    """)
    _run(script, runtime_role_url)
