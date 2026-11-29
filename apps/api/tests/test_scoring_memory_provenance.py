from __future__ import annotations

import pytest

from app.events import EventValidationError
from app.events.scoring_evidence import SCORING_EVIDENCE_PROJECTION_VERSION
from app.services.memory import session_digest_service
from app.repositories.runtime import session_repository
from helpers import create_frozen_session


def test_session_scoring_digest_excludes_client_observed_and_legacy_events(client) -> None:
    session = create_frozen_session(candidate_id="candidate_digest")
    session_repository.append_events(
        session.id,
        [
            {
                "event_type": "session_started",
                "payload": {"source": "preflight_accepted"},
            }
        ],
        producer="session_lifecycle",
    )
    session_repository.append_events(
        session.id,
        [
            {
                "event_type": "verification_step_completed",
                "payload": {"receipt_id": "verification-1"},
            }
        ],
        producer="execution_runtime",
    )
    session_repository.append_events(
        session.id,
        [
            {"event_type": "checkpoint_saved", "payload": {}},
            {"event_type": "tab_blur_detected", "payload": {}},
            {"event_type": "html_surface_loaded", "payload": {}},
        ],
        producer="session_ingest",
    )

    digest = session_digest_service.refresh(
        session.id,
        tenant_id=session.tenant_id,
        force=True,
    )

    assert digest.last_event_offset == 5
    assert digest.facts_json["scoring_evidence_projection_version"] == (
        SCORING_EVIDENCE_PROJECTION_VERSION
    )
    assert digest.facts_json["event_count"] == 2
    assert digest.facts_json["event_type_counts"] == {
        "session_started": 1,
        "verification_step_completed": 1,
    }
    assert "checkpoint_saved" not in digest.summary_text
    assert "tab_blur_detected" not in digest.summary_text
    assert "verification" not in digest.open_questions


def test_wrong_producer_known_event_cannot_satisfy_digest_verification(client) -> None:
    session = create_frozen_session(candidate_id="candidate_digest_wrong_producer")
    with pytest.raises(EventValidationError, match="producer .* is not allowed"):
        session_repository.append_events(
            session.id,
            [{"event_type": "verification_step_completed", "payload": {}}],
            producer="session_lifecycle",
        )

    digest = session_digest_service.refresh(
        session.id,
        tenant_id=session.tenant_id,
        force=True,
    )

    assert digest.facts_json["event_count"] == 0
    assert digest.facts_json["event_type_counts"] == {}
    assert digest.open_questions == ["verification"]
