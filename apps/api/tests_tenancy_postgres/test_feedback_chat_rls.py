"""Real runtime-role negatives for the chat table and both candidate routes."""
import os
import subprocess
import sys
import textwrap

import pytest

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


@pytest.mark.parametrize("single", [False, True])
def test_feedback_chat_table_and_endpoints_isolate_tenants(migrated_database_url, runtime_role_url, single):
    script = textwrap.dedent('''
        from datetime import datetime, timezone
        from uuid import uuid4
        from fastapi.testclient import TestClient
        from sqlalchemy import select, text
        from sqlalchemy.exc import DBAPIError
        from app.core.principal_context import PrincipalContext, with_principal
        from app.core.security import issue_access_token
        from app.db.router import get_session_for_tenant
        from app.main import app
        from app.models.entities import FeedbackChatMessageModel
        from app.models.events import EventLogModel
        from app.models.jobs import JobRunModel
        from app.services.org_directory import ensure_organization
        from app.repositories.runtime import session_repository
        from helpers import create_frozen_session

        home, other = "chat_home_" + uuid4().hex, "chat_other_" + uuid4().hex
        ensure_organization(home)
        ensure_organization(other)
        def principal(tenant):
            return with_principal(PrincipalContext(tenant_id=tenant, user_id="candidate_1", actor_type="candidate_session", roles=("candidate",)))
        with principal(home):
            session = create_frozen_session(tenant_id=home, status="submitted", policy={"feedback_condition": "ai_feedback_chat", "attempt_index": 1, "raw_content_opt_in": True})
            from app.repositories.feedback_content import retain_feedback_content
            import hashlib
            instance_id = str(uuid4())
            body = "You asked for a check."
            session_repository.append_events(session.id, [{"event_type": "feedback_instance_served", "payload": {
                "instance_id": instance_id, "score_run_id": str(uuid4()), "content_sha256": hashlib.sha256(body.encode()).hexdigest()}}],
                producer="session_lifecycle", on_insert=lambda db: retain_feedback_content(db, tenant_id=home,
                    session_id=str(session.id), instance_id=instance_id, content={"text": body, "debrief": {"scoring_protocol": "steps_v1"}}))
            message_id = str(uuid4())
            with get_session_for_tenant(home) as db:
                db.add(FeedbackChatMessageModel(id=message_id, tenant_id=home, session_id=str(session.id), role="candidate",
                    text="PRIVATE_CHAT_TEXT", created_at=datetime.now(timezone.utc), llm_call_id=None, status="delivered"))
                db.commit()
                assert db.scalar(select(FeedbackChatMessageModel.text)) == "PRIVATE_CHAT_TEXT"
                assert db.execute(text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname='feedback_chat_messages'")).one() == (True, True)
        def headers(tenant):
            return {"Authorization": "Bearer " + issue_access_token(role="candidate", user_id="candidate_1", tenant_id=tenant).access_token}
        from app.services import feedback_chat
        # The persisted bundle is exercised by the ordinary API integration test.
        feedback_chat._session_record = lambda _, **kw: {"feedback_bundle": {
            "messages": [], "sources": [], "final_files": [], "revisions": [], "plan_items": [], "judges": {}}}
        with principal(home), get_session_for_tenant(home) as db:
            feedback_chat._append_locked(db, session.id, home, "feedback_chat_label_flagged",
                {"message_id": message_id, "move_id": "del_6", "review_kind": "move_label", "plan_item_id": None})
            db.commit()
        client = TestClient(app)
        path = f"/v1/sessions/{session.id}/feedback-chat"
        home_read = client.get(path, headers=headers(home))
        assert home_read.status_code == 200, home_read.text
        assert home_read.json()["messages"][0]["text"] == "PRIVATE_CHAT_TEXT"
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        def staff(tenant):
            return {"Authorization": "Bearer " + provisioned_access_token(role="hiring_specialist", user_id="reviewer_" + tenant, tenant_id=tenant).access_token}
        staff_read = client.get(path, headers=staff(home))
        assert staff_read.status_code == 200, staff_read.text
        assert staff_read.json()["messages"][0]["text"] == "PRIVATE_CHAT_TEXT"
        assert client.get(path, headers=staff(other)).status_code == 404
        for method, suffix, kwargs in [("get", "", {}), ("post", "/messages", {"json": {"text": "Intrusion"}})]:
            response = getattr(client, method)(path + suffix, headers=headers(other), **kwargs)
            assert response.status_code == 404, response.text
        reply_id = str(uuid4())
        with principal(home), get_session_for_tenant(home) as db:
            db.add(FeedbackChatMessageModel(id=reply_id, tenant_id=home, session_id=str(session.id), role="assistant",
                text="", created_at=datetime.now(timezone.utc), status="pending"))
            db.commit()
            original_events = [(row.id, row.event_type, row.payload) for row in db.scalars(select(EventLogModel).order_by(EventLogModel.id))]
        with principal(other), get_session_for_tenant(other) as db:
            job = JobRunModel(id=str(uuid4()), tenant_id=other, created_by="candidate_1", job_type="feedback_chat_reply",
                target_type="session", target_id=str(session.id), status="pending", max_attempts=1,
                request_payload=dict(session_id=str(session.id), reply_id=reply_id, message_id=message_id))
            db.add(job)
            db.commit()
            db.refresh(job)
            db.expunge(job)
        from app.services.jobs import _execute_job_with_principal
        try:
            _execute_job_with_principal(job)
        except RuntimeError as error:
            assert str(error) == "feedback_chat_reply_not_found", str(error)
        else:
            raise AssertionError("cross-tenant reply worker succeeded")
        with principal(home), get_session_for_tenant(home) as db:
            row = db.get(FeedbackChatMessageModel, reply_id)
            assert (row.status, row.text, row.llm_call_id) == ("pending", "", None)
            assert [(row.id, row.event_type, row.payload) for row in db.scalars(select(EventLogModel).order_by(EventLogModel.id))] == original_events
        with principal(other), get_session_for_tenant(other) as db:
            assert list(db.scalars(select(FeedbackChatMessageModel))) == []
            assert list(db.scalars(select(EventLogModel).where(EventLogModel.event_type == "feedback_chat_label_flagged"))) == []
            result = db.execute(text("UPDATE feedback_chat_messages SET text='changed' WHERE id=:id"), {"id": message_id})
            assert result.rowcount == 0
            try:
                db.add(FeedbackChatMessageModel(id=str(uuid4()), tenant_id=home, session_id=str(session.id), role="candidate",
                    text="intrusion", created_at=datetime.now(timezone.utc), llm_call_id=None, status="delivered"))
                db.flush()
            except DBAPIError:
                db.rollback()
            else:
                raise AssertionError("cross-tenant insert succeeded")
    ''')
    if single:
        script = script.replace('"attempt_index": 1', '"attempt_role": "single"')
    env = {**os.environ, "AIW_DATABASE_URL": runtime_role_url, "AIW_DATABASE_OWNER_URL": "",
           "AIW_SKIP_STARTUP_PROBE": "false", "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
           "AIW_MODEL_PROVIDER": "smoke", "LITELLM_MODE": "PRODUCTION", "AIW_SESSION_EXECUTOR_BACKEND": "local_subprocess",
           "PYTHONPATH": os.pathsep.join(("apps/api", "apps/api/tests", "packages/aiw-scoring/src"))}
    result = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
