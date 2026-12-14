from __future__ import annotations

from copy import deepcopy
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql, sqlite

from app.models.workspace import (
    CandidateWorkspaceContextItemModel,
)
from app.repositories.session_reads import lock_session
from app.repositories.sql_store_domains.values import _now, _to_storage_key
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceContextError


def _purged_segment(segment: Any) -> Any:
    """Retention clears a source quote's text; its hash and quote_verified stay (source-html-v1.md)."""
    if isinstance(segment, dict) and segment.get("quote") is not None:
        return {"quote": None, "quote_sha256": segment.get("quote_sha256"),
                "quote_verified": segment.get("quote_verified")}
    return segment


def purge_context_quotes(db: Any, *, tenant_id: str, session_id: str, dry_run: bool = False) -> list[str]:
    """Return the context items of a session that hold quote text; clear it unless dry_run.

    Pending, removed and consumed items alike: a quote is candidate-selected source text.
    The caller owns the transaction.
    """
    rows = db.execute(select(CandidateWorkspaceContextItemModel).where(
        CandidateWorkspaceContextItemModel.tenant_id == tenant_id,
        CandidateWorkspaceContextItemModel.session_id == _to_storage_key(session_id),
    ).order_by(CandidateWorkspaceContextItemModel.context_item_id)).scalars().all()
    retained = [row for row in rows if any(_purged_segment(segment) is not segment
                                           for segment in row.segments or [])]
    if not dry_run:
        for row in retained:
            row.segments = [_purged_segment(segment) for segment in row.segments]
    return [row.context_item_id for row in retained]


def _lock_context_session(db, tenant_id: str, session_id: str) -> None:
    from app.repositories.session_clock import PAUSED_DETAIL, timebox_paused
    from app.repositories.timebox_events import list_timebox_events

    if lock_session(db, tenant_id, session_id) is None:
        raise CandidateWorkspaceContextError("candidate_workspace_context_source_invalid")
    if timebox_paused(list_timebox_events(session_id, db=db)):
        raise CandidateWorkspaceContextError(PAUSED_DETAIL)


class SQLWorkspaceContextMixin:
    def purge_candidate_workspace_context_quotes(
        self,
        *,
        tenant_id: str,
        session_id: str,
        dry_run: bool = False,
    ) -> list[str]:
        with self._tenant_session_factory() as db:
            retained = purge_context_quotes(db, tenant_id=tenant_id, session_id=session_id, dry_run=dry_run)
            if not dry_run:
                db.commit()
            return retained

    def create_candidate_workspace_context_item(
        self,
        *,
        tenant_id: str,
        session_id: str,
        context_item_id: str,
        created_by_subject: str,
        source_kind: str,
        source_id: str,
        source_revision_id: str | None,
        source_content_hash: str,
        segments: list[dict[str, Any]],
        max_pending: int,
    ) -> tuple[dict[str, Any], bool]:
        session_key = _to_storage_key(session_id)
        now = _now()
        with self._tenant_session_factory() as db:
            _lock_context_session(db, tenant_id, session_key)
            model = CandidateWorkspaceContextItemModel
            lookup = select(model).where(model.tenant_id == tenant_id, model.context_item_id == context_item_id)
            existing = db.execute(lookup).scalar_one_or_none()
            expected = {
                "session_id": session_key,
                "created_by_subject": created_by_subject,
                "source_kind": source_kind,
                "source_id": source_id,
                "source_revision_id": source_revision_id,
                "source_content_hash": source_content_hash,
                "segments": segments,
            }
            if existing is None:
                pending_count = db.execute(
                    select(func.count(model.context_item_id)).where(
                        model.tenant_id == tenant_id,
                        model.session_id == session_key,
                        model.created_by_subject == created_by_subject,
                        model.removed_at.is_(None),
                        model.consumed_by_request_message_id.is_(None),
                    )
                ).scalar_one()
                if pending_count >= max_pending:
                    raise CandidateWorkspaceContextError(
                        "candidate_workspace_context_limit_reached"
                    )
                # PostgreSQL's session lock protects the quota. The primary key
                # covers the same context ID being inserted by another session.
                insert = sqlite.insert if db.get_bind().dialect.name == "sqlite" else postgresql.insert
                row = db.scalar(
                    insert(model)
                    .values(tenant_id=tenant_id, context_item_id=context_item_id, created_at=now, **expected)
                    .on_conflict_do_nothing(index_elements=[model.tenant_id, model.context_item_id])
                    .returning(model)
                )
                if row is not None:
                    db.commit()
                    return self._workspace_context_payload(row), True
                existing = db.execute(lookup).scalar_one()
            if any(getattr(existing, key) != value for key, value in expected.items()):
                raise CandidateWorkspaceContextError(
                    "candidate_workspace_context_id_conflict"
                )
            return self._workspace_context_payload(existing), False

    def list_candidate_workspace_context_items(
        self,
        *,
        tenant_id: str,
        session_id: str,
        created_by_subject: str,
        consumed_by_request_message_id: str | None = None,
        pending_only: bool = False,
    ) -> list[dict[str, Any]]:
        statement = select(CandidateWorkspaceContextItemModel).where(
            CandidateWorkspaceContextItemModel.tenant_id == tenant_id,
            CandidateWorkspaceContextItemModel.session_id
            == _to_storage_key(session_id),
            CandidateWorkspaceContextItemModel.created_by_subject
            == created_by_subject,
        )
        if consumed_by_request_message_id is not None:
            statement = statement.where(
                CandidateWorkspaceContextItemModel.consumed_by_request_message_id
                == consumed_by_request_message_id
            )
        if pending_only:
            statement = statement.where(
                CandidateWorkspaceContextItemModel.removed_at.is_(None),
                CandidateWorkspaceContextItemModel.consumed_by_request_message_id.is_(
                    None
                ),
            )
        statement = statement.order_by(
            CandidateWorkspaceContextItemModel.created_at,
            CandidateWorkspaceContextItemModel.context_item_id,
        )
        with self._tenant_session_factory() as db:
            rows = db.execute(statement).scalars().all()
            return [self._workspace_context_payload(row) for row in rows]

    def remove_candidate_workspace_context_item(
        self,
        *,
        tenant_id: str,
        session_id: str,
        context_item_id: str,
        created_by_subject: str,
    ) -> tuple[dict[str, Any], bool]:
        with self._tenant_session_factory() as db:
            _lock_context_session(db, tenant_id, session_id)
            row = db.execute(
                select(CandidateWorkspaceContextItemModel)
                .where(
                    CandidateWorkspaceContextItemModel.tenant_id == tenant_id,
                    CandidateWorkspaceContextItemModel.session_id
                    == _to_storage_key(session_id),
                    CandidateWorkspaceContextItemModel.context_item_id
                    == context_item_id,
                    CandidateWorkspaceContextItemModel.created_by_subject
                    == created_by_subject,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if row is None:
                raise CandidateWorkspaceContextError(
                    "candidate_workspace_context_not_found"
                )
            if row.consumed_by_request_message_id is not None:
                raise CandidateWorkspaceContextError(
                    "candidate_workspace_context_unavailable"
                )
            changed = row.removed_at is None
            if changed:
                row.removed_at = _now()
                db.commit()
            return self._workspace_context_payload(row), changed

    @staticmethod
    def _workspace_context_payload(
        row: CandidateWorkspaceContextItemModel,
    ) -> dict[str, Any]:
        return {
            "tenant_id": row.tenant_id,
            "context_item_id": row.context_item_id,
            "session_id": row.session_id,
            "created_by_subject": row.created_by_subject,
            "source_kind": row.source_kind,
            "source_id": row.source_id,
            "source_revision_id": row.source_revision_id,
            "source_content_hash": row.source_content_hash,
            "segments": deepcopy(row.segments),
            "created_at": row.created_at.isoformat(),
            "removed_at": row.removed_at.isoformat() if row.removed_at else None,
            "consumed_by_request_message_id": row.consumed_by_request_message_id,
        }
