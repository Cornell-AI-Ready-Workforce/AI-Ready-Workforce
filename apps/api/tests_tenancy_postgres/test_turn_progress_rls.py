"""L530 turn progress: headings and tool steps reach only the principal's tenant, in the database and in the live store."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import fakeredis
import pytest
from sqlalchemy import select, text

from app.core.principal_context import PrincipalContext, with_principal
from app.core.workspace_errors import WorkspaceConflictError
from app.models.model_calls import LLMCallRecordModel
from app.models.workspace import CandidateWorkspaceToolInvocationModel
from app.projections import stream as stream_module
from app.projections.stream import StreamSliceError, load_stream_slice
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_turn import progress_view, turn_progress_store
from tests_tenancy_postgres.test_event_stream_append_only import _factory, _seed_session

pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]
LABEL_CONTEXT = {"artifacts_by_id": {}, "artifact_paths": {"outputs/memo.md"}, "assistant_mode": "assessment",
                 "assistant_persona": None}


def _principal(tenant_id: str) -> PrincipalContext:
    return PrincipalContext(tenant_id=tenant_id, user_id="cand", actor_type="candidate_session", roles=("candidate",))


def _seed_turn(owner_engine, tenant_id: str, session_id: str, turn_id: str, now: datetime) -> None:
    with with_principal(_principal(tenant_id)), _factory(owner_engine)() as db:
        db.execute(text(
            """
            INSERT INTO event_logs (
                id, tenant_id, session_id, event_type, payload, created_at,
                stream_position, occurred_at, schema_version, actor, producer_event_id
            ) VALUES (
                :id, :tenant_id, :sid, 'assistant_turn_started', CAST(:payload AS json), :now,
                1, :now, '0.3.0', 'assistant', :producer_event_id
            )
            """
        ), {
            "id": str(uuid4()), "tenant_id": tenant_id, "sid": session_id, "now": now,
            "payload": json.dumps({"assistant_turn_id": turn_id}), "producer_event_id": uuid4().hex,
        })
        db.add(LLMCallRecordModel(
            id=str(uuid4()), tenant_id=tenant_id, agent_type="assistant", provider="litellm",
            model_id_called="assistant-alias", model_id_served="assistant-served",
            purpose="candidate_workspace_assistant_turn", session_id=session_id, assistant_turn_id=turn_id,
            step_index=0, request_fingerprint="a" * 64, request_params={}, raw_response_body="{}",
            latency_ms=900, thought_heading="Tenant A durable heading", created_at=now,
        ))
        db.add(CandidateWorkspaceToolInvocationModel(
            invocation_id=str(uuid4()), tenant_id=tenant_id, session_id=session_id, assistant_turn_id=turn_id,
            request_message_id=str(uuid4()), step_index=0, provider_tool_call_id="call-0", tool_name="read",
            arguments={"path": "outputs/memo.md"}, status="completed", result={"ok": True}, result_sha256="a" * 64,
            created_at=now + timedelta(seconds=1), completed_at=now + timedelta(seconds=2),
        ))
        db.commit()


def _ended_turn_steps(tenant_id: str, session_id: str, turn_id: str, records: list, now: datetime) -> list:
    """The steps of the turn's assistant_turn item, built from the given turn id."""
    stream = SimpleNamespace(tenant_id=tenant_id, session_id=session_id, llm_call_records=records, events=[])
    starts = {turn_id: ("request", {"stream_position": 1, "occurred_at": now.isoformat()})}
    terminals = {turn_id: ("request", {"event_type": "assistant_turn_completed", "occurred_at": now.isoformat()})}
    items, _live = progress_view.turn_progress(
        stream, starts, terminals, None, tool_events={}, label_context=LABEL_CONTEXT,
    )
    return [step.get("heading") or step.get("label") for step in items[0]["steps"]]


def test_turn_progress_reads_only_the_principals_tenant(owner_engine, runtime_engine, monkeypatch):
    tenant_a, tenant_b = "turn_progress_a_" + uuid4().hex[:8], "turn_progress_b_" + uuid4().hex[:8]
    session_id, turn_id, now = _seed_session(owner_engine, tenant_a), str(uuid4()), datetime.now(timezone.utc)
    _seed_turn(owner_engine, tenant_a, session_id, turn_id, now)
    live_store = turn_progress_store.RedisTurnProgressStore(fakeredis.FakeRedis(decode_responses=True))
    monkeypatch.setattr(turn_progress_store, "get_turn_progress_store", lambda: live_store)
    live_store.set(turn_progress_store.progress_key(tenant_a, session_id, turn_id), json.dumps({
        "step_index": 1, "started_at": datetime.now(timezone.utc).isoformat(), "heading": "Tenant A live heading",
    }), ttl_seconds=600)
    runtime_factory = _factory(runtime_engine)
    monkeypatch.setattr(stream_module, "get_session_for_tenant", lambda tenant_id: runtime_factory())
    monkeypatch.setattr(progress_view, "get_session_for_tenant", lambda tenant_id: runtime_factory())

    with with_principal(_principal(tenant_b)):
        with runtime_factory() as db:
            assert db.scalar(text("SELECT current_user")) == "aiw_app_test"
            assert db.execute(text(
                "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user"
            )).one() == (False, False)
            assert db.execute(text(
                "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = 'llm_call_records'"
            )).one() == (True, True)
            assert db.scalars(select(LLMCallRecordModel.thought_heading).where(
                LLMCallRecordModel.session_id == session_id,
            )).all() == []
        for claimed_tenant in (tenant_b, tenant_a):
            with pytest.raises(StreamSliceError, match="session_not_found"):
                load_stream_slice(session_id, tenant_id=claimed_tenant)
            # The turn id comes from the RLS-scoped event stream, so no live key is built.
            assert progress_view.live_turn_progress(session_id, tenant_id=claimed_tenant) is None
            assert progress_view._invocations_by_turn(claimed_tenant, session_id) == {}
            with pytest.raises(WorkspaceConflictError, match="candidate_workspace_conversation_malformed"):
                workspace_service.conversation_items(session_id, tenant_id=claimed_tenant, session={"candidate_id": "cand"})
            # Even a known turn id builds no step from tenant A's tool rows.
            assert _ended_turn_steps(claimed_tenant, session_id, turn_id, [], now) == []

    with with_principal(_principal(tenant_a)):
        stream = load_stream_slice(session_id, tenant_id=tenant_a)
        assert [record["thought_heading"] for record in stream.llm_call_records] == ["Tenant A durable heading"]
        assert progress_view.live_turn_progress(session_id, tenant_id=tenant_a)["heading"] == "Tenant A live heading"
        assert _ended_turn_steps(tenant_a, session_id, turn_id, stream.llm_call_records, now) == [
            "Tenant A durable heading", "Read memo.md",
        ]
