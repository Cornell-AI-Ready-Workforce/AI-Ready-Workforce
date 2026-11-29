from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import update

from app.db.session import SessionLocal
from app.models.assessments import (
    AssessmentParticipantModel,
)
from app.models.workspace import (
    CandidateWorkspaceArtifactRevisionModel,
    CandidateWorkspaceMessageModel,
    CandidateWorkspaceToolInvocationModel,
)
from app.models.events import (
    EventLogModel,
)
from app.models.entities import (
    FeedbackChatMessageModel,
)
from app.models.model_calls import (
    LLMCallRecordModel,
)
from app.schemas.contracts import Interpretation, Report
from app.services.research_exports import build_derived_research_export, build_raw_research_export
from helpers import persist_scored_result, steps_score
from retired_rows import RETIRED, store_retired_score
from scripts.build_audit_packet import main
from test_ws19_research_exports import _seed_attempt_pair

OTHER_EMAIL = "other.person@example.test"
OTHER_LABEL = "Research Candidate Attempt 2"
QUESTION = {
    "prompt": "Which room should the team use?",
    "options": [{"id": "hall", "label": "Main hall"}, {"id": "lab", "label": "Science lab"}],
    "allow_free_text": False,
}


def _event(session_id, position, event_type, payload, at):
    return EventLogModel(
        id=str(uuid4()), tenant_id="tenant_a", session_id=session_id, event_type=event_type, payload=payload,
        created_at=at, stream_position=position, occurred_at=at, schema_version="0.3", actor="system",
        producer="session_lifecycle", trust_class="server_asserted", producer_event_id=f"packet-{event_type}",
    )


def _llm_call(session_id, purpose, prompt_messages, response, at, **fields):
    return LLMCallRecordModel(
        id=str(uuid4()), tenant_id="tenant_a", agent_type="evaluator", provider="test",
        model_id_called="test-model-alias", model_id_served="test-model-served", purpose=purpose,
        session_id=session_id, request_fingerprint="f" * 64, request_params={"prompt_messages": prompt_messages},
        raw_response_body=response, latency_ms=10, created_at=at, **fields,
    )


@pytest.fixture
def export(client, admin_headers, tmp_path, request):
    run, (target, other) = _seed_attempt_pair(client, admin_headers)
    now = datetime.now(timezone.utc)
    invocation_id = str(uuid4())
    with SessionLocal.begin() as db:
        # The shared fixture gives both participants one email; the other one needs its own.
        db.execute(
            update(AssessmentParticipantModel)
            .where(AssessmentParticipantModel.session_id == other)
            .values(participant_email=OTHER_EMAIL)
        )
        db.add(CandidateWorkspaceToolInvocationModel(
            invocation_id=invocation_id, tenant_id="tenant_a", session_id=target, assistant_turn_id=str(uuid4()),
            request_message_id="message-1", step_index=0, provider_tool_call_id="tool-call-question",
            tool_name="question", arguments=QUESTION, status="completed", result=QUESTION, result_sha256="a" * 64,
            created_at=now, updated_at=now, completed_at=now,
        ))
        db.add(CandidateWorkspaceMessageModel(
            message_id="question-1", tenant_id="tenant_a", session_id=target, role="assistant",
            body=QUESTION["prompt"], seq=2, created_by_actor="assistant", created_at=now + timedelta(seconds=1),
            metadata_json={"interaction_type": "question", "assistant_tool_invocation_id": invocation_id,
                           "question": QUESTION},
        ))
        db.add(CandidateWorkspaceMessageModel(
            message_id="answer-1", tenant_id="tenant_a", session_id=target, role="user", body="Science lab",
            seq=3, created_by_actor="candidate", created_at=now + timedelta(seconds=2),
            metadata_json={"interaction_type": "question_answer", "question_message_id": "question-1",
                           "selected_option_id": "lab", "free_text": None},
        ))
        db.add(CandidateWorkspaceArtifactRevisionModel(
            revision_id="revision-1b", tenant_id="tenant_a", session_id=target, artifact_id="artifact-1",
            parent_revision_id="revision-1", revision_number=2, content="Attempt 1 revision body, edited",
            content_hash=hashlib.sha256(b"Attempt 1 revision body, edited").hexdigest(), metadata_json={},
            created_by_actor="candidate", created_by_subject="research-candidate", creation_reason="candidate_save",
            client_save_id=str(uuid4()), created_at=now + timedelta(seconds=3),
        ))
        db.add(_event(target, 3, "assistant_turn_completed", {"assistant_persona": "generic_v3"}, now))
        db.add(_event(target, 4, "session_submitted", {"workspace_deliverables": [
            {"deliverable_key": "memo", "artifact_id": "artifact-1", "revision_id": "revision-1b", "content_hash": "x"},
        ]}, now + timedelta(seconds=4)))
        db.add(_llm_call(target, "candidate_workspace_assistant_turn",
                         [{"role": "system", "content": "Workspace assistant system prompt"},
                          {"role": "user", "content": "Help me plan"}], "Assistant reply", now))
        db.add(FeedbackChatMessageModel(id=str(uuid4()), tenant_id="tenant_a", session_id=target, role="candidate",
                                        text="Why is my delegation low?", created_at=now, status="delivered"))

    protocol = getattr(request, "param", "steps_v1")
    if protocol in RETIRED:
        store_retired_score(target, protocol=protocol)
    else:
        score = steps_score(UUID(target))
        report = Report(session_id=UUID(target), score_result=score, interpretation=Interpretation(summary="Synthetic."))
        score_run_id = str(persist_scored_result(target, score, report=report).score_run_id)
        job_id = str(uuid4())
        with SessionLocal.begin() as db:
            # The steps score job records its judge calls with a dimension and its card calls without one.
            for ordinal, (purpose, dimension) in enumerate((("steps_judge", "delegation"), ("steps_cards", None))):
                db.add(_llm_call(target, purpose, [{"role": "user", "content": f"Scorer prompt {ordinal}"}],
                                 f"Scorer response {ordinal}", now + timedelta(seconds=10 + ordinal), job_id=job_id,
                                 score_run_id=score_run_id, call_ordinal=ordinal, dimension=dimension))

    raw_path, derived_path = tmp_path / "raw.zip", tmp_path / "derived.zip"
    with build_raw_research_export(run_id=UUID(run["id"]), tenant_id="tenant_a") as raw:
        raw_path.write_bytes(raw.read())
    derived_path.write_bytes(build_derived_research_export(run_id=UUID(run["id"]), tenant_id="tenant_a"))
    return {"target": target, "other": other, "raw": raw_path, "derived": derived_path}


def _packet(export, tmp_path, session=None):
    out = tmp_path / "packet"
    main(["--raw", str(export["raw"]), "--derived", str(export["derived"]),
          "--session", session or export["target"], "--out", str(out)])
    return out


def test_packet_keeps_only_the_target_session_and_no_other_participant_identity(export, tmp_path):
    out = _packet(export, tmp_path)
    files = {path.relative_to(out).as_posix(): path.read_text(encoding="utf-8")
             for path in out.rglob("*") if path.is_file()}

    assert "Full workspace message body 1" in files["02_interaction_log.md"]
    for path, text in files.items():
        for forbidden in (export["other"], "Full workspace message body 2", OTHER_EMAIL, OTHER_LABEL):
            assert forbidden not in text, (path, forbidden)


@pytest.mark.parametrize("export", RETIRED, indirect=True)
def test_retired_score_exits_non_zero_and_writes_no_packet(export, tmp_path):
    with pytest.raises(SystemExit) as exited:
        _packet(export, tmp_path)

    assert exited.value.code == (
        f"build_audit_packet: session {export['target']} has a retired score: scoring_protocol_retired")
    assert not (tmp_path / "packet").exists()


def test_unknown_session_exits_non_zero_with_a_message(export, tmp_path):
    unknown = str(uuid4())

    with pytest.raises(SystemExit) as exited:
        _packet(export, tmp_path, session=unknown)

    assert exited.value.code == f"build_audit_packet: session {unknown} is not in raw.zip"
    assert not (tmp_path / "packet").exists()
