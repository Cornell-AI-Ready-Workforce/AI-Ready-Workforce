"""Stored turn classifications still export; the legacy scorer that wrote them is retired."""

from json import loads
from uuid import uuid4

from app.db.session import SessionLocal
from app.models.sessions import SessionClassifiedActionModel
from helpers import create_frozen_session, persist_scored_result, steps_score


def test_raw_export_contains_classification_rows_and_reuse_count(client):
    from app.services.platform_operator_exports import read_tenant_candidate_data

    session = create_frozen_session(status="scored")
    with SessionLocal() as db:
        for position in range(4):
            db.add(SessionClassifiedActionModel(
                id=str(uuid4()), tenant_id=session.tenant_id, session_id=str(session.id),
                classifier_version="0.23.0:test", covered_from_position=position, covered_to_position=position + 1,
                request_message_id=f"ask-{position}", entry={}, rejection_reasons=[]))
        db.commit()
    persist_scored_result(session.id, steps_score(session.id).model_copy(update={"classified_turns_reused": 2}))
    files = read_tenant_candidate_data(session.tenant_id)
    rows = [loads(line) for line in files["tables/session_classified_actions.jsonl"].splitlines()]
    assert len(rows) == 4
    scores = [loads(line) for line in files["tables/score_results.jsonl"].splitlines()]
    assert scores[0]["classified_turns_reused"] == 2
