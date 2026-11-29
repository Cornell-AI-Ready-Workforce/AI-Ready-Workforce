"""L539: a surface that holds no score read of its own refuses a session whose served score is retired.

A Task 2 read that serves no score from its Task 1 report reads past a retired Task 1 score instead
(report_unless_retired).
"""

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from app.repositories.runtime import scoring_repository
from app.schemas.contracts import Report
from app.schemas.score_protocols import ScoringProtocolRetiredError, frozen_scoring_protocol, refuse_retired_protocol
from app.schemas.sessions import Session


def report_unless_retired(session_id: UUID) -> Report | None:
    """The served report, or None when its score is retired: for a read that serves no score from it."""
    try:
        return scoring_repository.get_report(session_id)
    except ScoringProtocolRetiredError:
        return None


def refuse_retired_score(session_id: UUID, *, tenant_id: str) -> None:
    """Raise ScoringProtocolRetiredError when the session's served score is not steps_v1."""
    summary = scoring_repository.get_reports({session_id}, tenant_id=tenant_id).get(session_id)
    if summary is not None:
        refuse_retired_protocol(summary.score_result.scoring_protocol)


def refuse_retired_snapshot(instrument_snapshot: Mapping[str, Any]) -> None:
    """Raise ScoringProtocolRetiredError when the session is not frozen on steps_v1."""
    refuse_retired_protocol(frozen_scoring_protocol(instrument_snapshot.get("flow_config")))


def refuse_retired_session(session: Session) -> None:
    """A candidate page refuses a session not frozen on steps_v1, or one whose served score is retired.

    A retired score job fails before it stores a score, so the frozen protocol alone marks the final state (L541).
    """
    refuse_retired_snapshot(session.instrument_snapshot)
    refuse_retired_score(session.id, tenant_id=session.tenant_id)
