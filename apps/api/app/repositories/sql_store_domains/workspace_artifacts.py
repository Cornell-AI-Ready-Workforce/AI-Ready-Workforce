from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import null, select, text, update

from app.events.registry import build_stream_events
from app.models.workspace import (
    CandidateWorkspaceArtifactModel,
    CandidateWorkspaceArtifactRevisionModel,
)
from app.repositories.session_reads import lock_session


def purge_revision_content(db: Any, *, tenant_id: str, session_id: str, purged_at: datetime) -> int:
    """Clear revision bodies in the caller's transaction without granting runtime revision UPDATE."""
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        purged = db.execute(
            text(
                "SELECT purge_candidate_workspace_revision_content("
                ":tenant_id, :session_id)"
            ),
            {
                "tenant_id": tenant_id,
                "session_id": session_id,
            },
        ).scalar_one()
    else:
        result = db.execute(
            update(CandidateWorkspaceArtifactRevisionModel)
            .where(
                CandidateWorkspaceArtifactRevisionModel.tenant_id
                == tenant_id,
                CandidateWorkspaceArtifactRevisionModel.session_id
                == session_id,
                CandidateWorkspaceArtifactRevisionModel.content.is_not(
                    None
                ),
            )
            .values(content=null(), content_purged_at=purged_at)
        )
        purged = result.rowcount or 0
    return int(purged)


class SQLWorkspaceArtifactsMixin:
    def list_candidate_workspace_artifact_revisions(
        self,
        artifact_id: str,
    ) -> list[dict[str, Any]]:
        with self._tenant_session_factory() as db:
            rows = (
                db.execute(
                    select(CandidateWorkspaceArtifactRevisionModel)
                    .where(CandidateWorkspaceArtifactRevisionModel.artifact_id == artifact_id)
                    .order_by(CandidateWorkspaceArtifactRevisionModel.revision_number.asc())
                )
                .scalars()
                .all()
            )
            return [self.candidate_workspace_artifact_revisions._serialize_row(row) for row in rows]

    def purge_candidate_workspace_revision_content(
        self,
        *,
        tenant_id: str,
        session_id: str,
        purged_at: datetime,
    ) -> int:
        with self._tenant_session_factory() as db:
            purged = purge_revision_content(db, tenant_id=tenant_id, session_id=session_id, purged_at=purged_at)
            db.commit()
            return purged

    def record_candidate_workspace_save_conflict(
        self,
        *,
        tenant_id: str,
        session_id: str,
        candidate_id: str,
        artifact_id: str,
        base_revision_id: str,
        base_content_hash: str | None,
        client_save_id: str,
    ) -> None:
        """Append one content-free conflict fact after the failed save rolls back."""
        with self._tenant_session_factory() as db:
            locked_session = lock_session(db, tenant_id, session_id)
            if locked_session is None or locked_session.candidate_id != candidate_id:
                return
            artifact = db.execute(
                select(CandidateWorkspaceArtifactModel).where(
                    CandidateWorkspaceArtifactModel.artifact_id == artifact_id,
                    CandidateWorkspaceArtifactModel.tenant_id == tenant_id,
                    CandidateWorkspaceArtifactModel.session_id == session_id,
                )
            ).scalar_one_or_none()
            if artifact is None:
                return
            current = db.execute(
                select(CandidateWorkspaceArtifactRevisionModel.revision_id, CandidateWorkspaceArtifactRevisionModel.content_hash).where(
                    CandidateWorkspaceArtifactRevisionModel.revision_id
                    == artifact.latest_revision_id,
                    CandidateWorkspaceArtifactRevisionModel.tenant_id == tenant_id,
                )
            ).one_or_none()
            if current is None:
                return
            events = build_stream_events(
                [
                    {
                        "event_type": "artifact_save_conflicted",
                        "payload": {
                            "actor_type": "candidate",
                            "candidate_subject": candidate_id,
                            "artifact_id": artifact_id,
                            "attempted_base_revision_id": base_revision_id,
                            "attempted_base_content_hash": base_content_hash,
                            "current_revision_id": current.revision_id,
                            "current_content_hash": current.content_hash,
                            "client_save_id": client_save_id,
                            "error_code": "stale_base_revision",
                        },
                        "producer_event_id": (
                            f"artifact-save-conflict:{client_save_id}"
                        ),
                    }
                ],
                producer="candidate_workspace",
            )
            self._append_candidate_workspace_tool_events(
                db,
                tenant_id=tenant_id,
                session_id=session_id,
                events=events,
            )
            db.commit()
