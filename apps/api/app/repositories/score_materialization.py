"""Session materialization after a current score and its feedback are published."""

from typing import Any, Callable
from app.repositories.sql_store import SQLStore
from app.schemas.sessions import Session
from app.schemas.contracts import EmployerSessionView


class ScoreMaterializationRepository:
    _store: SQLStore

    def finalize_score_session_materialization(
        self,
        *,
        tenant_id: str,
        expected_session: Session,
        completed_session: Session,
        employer_session_view_payload: dict[str, Any],
        projection_version: str,
        stream_position: int | None,
        fence: Callable[[Any], None] | None = None,
    ) -> Session:
        if expected_session.id != completed_session.id:
            raise ValueError("completed session id != expected session id")
        if expected_session.tenant_id != tenant_id or completed_session.tenant_id != tenant_id:
            raise ValueError("completed session tenant_id != finalize tenant")
        employer_view = EmployerSessionView.model_validate(
            employer_session_view_payload
        )
        if employer_view.session_id != completed_session.id:
            raise ValueError("employer session view session_id != completed session")
        if employer_view.tenant_id != tenant_id:
            raise ValueError("employer session view tenant_id != finalize tenant")
        self._store.finalize_score_session_materialization(
            tenant_id=tenant_id,
            session_id=completed_session.id,
            expected_status=expected_session.status,
            expected_final_response=expected_session.final_response,
            completed_status=completed_session.status,
            fence=fence,
            completed_final_response=completed_session.final_response,
            completed_updated_at=completed_session.updated_at,
            employer_session_view_payload=employer_view.model_dump(mode="json"),
            projection_version=projection_version,
            stream_position=stream_position,
        )
        return completed_session
