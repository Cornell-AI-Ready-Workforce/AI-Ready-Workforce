"""Post-submit reads bind the participant and the frozen session to the same caller."""
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import event

from app.models.assessments import AssessmentParticipantModel
from app.repositories import session_reads
from app.services import assessment_runs_records as records
from test_hot_json_reads import projected_store as projected_store


def test_candidate_assessment_read_uses_one_query_and_checks_both_identities(projected_store, monkeypatch):
    factory, ((sid, *_), (foreign, *_)) = projected_store
    monkeypatch.setattr(session_reads, "get_session_for_current_tenant", factory)
    with factory.begin() as db:
        for key, tenant in ((sid, "tenant_a"), (foreign, "tenant_b")):
            db.add(AssessmentParticipantModel(
                id=str(uuid4()), organization_id=tenant, task_family_id=str(uuid4()), session_id=key,
                participant_label="Fixture", participant_email="case@example.test", launch_token_hash=uuid4().hex,
                launch_metadata={"test": True},
            ))
    original = session_reads.get_session(factory, sid)
    calls = []
    event.listen(factory.kw["bind"], "before_cursor_execute", lambda _, __, sql, *args: calls.append(sql))

    participant, session = records._candidate_assessment(UUID(sid), tenant_id="tenant_a", candidate_id="candidate")
    assert session == original
    assert participant["organization_id"] == "tenant_a" and participant["session_id"] == sid
    assert participant["launch_metadata"] == {"test": True}
    assert len(calls) == 1
    assert "feedback_instance_content" not in calls[0]
    for key, who in ((sid, "other"), (foreign, "candidate"), (uuid4(), "candidate")):
        with pytest.raises(HTTPException) as error:
            records._candidate_assessment(UUID(str(key)), tenant_id="tenant_a", candidate_id=who)
        assert error.value.status_code == 404
