from __future__ import annotations

import math
import re
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Callable
from uuid import UUID, uuid4

from app.services.candidate_workspace_context import (
    MAX_CONTEXT_SEGMENTS, candidate_context_view, resolve_context_item,
)
from app.services.candidate_workspace_formats import (
    _normalized_workspace_content, workspace_canonical_write, writable_workspace_format,
)
from app.services.instrument_snapshot import deck_deliverable_keys  # noqa: F401 - public name
from app.services.platform_prompts import PLATFORM_AUTHORED_PROMPTS
from app.services.workspace_question_answers import validate_question_answer
from app.events.scoring_evidence import scoring_evidence_projection
from app.repositories.sql_store_domains.workspace_errors import (
    CandidateWorkspaceContextError,
    CandidateWorkspaceMessageConflictError,
    CandidateWorkspaceSaveError,
)
from app.repositories.runtime import session_repository
from app.repositories.session_clock import session_timebox_anchor
from app.repositories.store import store
from app.content.candidate_workspace_identity import (
    workspace_artifact_path,
    workspace_content_hash,
)
from app.core.workspace_errors import WorkspaceError, WorkspaceConflictError, WorkspacePermissionError


READ_ONLY_ARTIFACT_STATUSES = {"read_only", "source", "generated_evidence"}
VALID_MESSAGE_ROLES = {"candidate", "assistant"}
CANDIDATE_MESSAGE_INTERACTIONS = {None, "ask", "question_answer", "starting_suggestion"}
ASSISTANT_MESSAGE_INTERACTIONS = {None, "question"}
CONVERSATION_DISPLAY_STATES = {
    "pending": "awaiting_approval",
    "allowed": "applying",
    "applied": "applied",
    "denied": "not_applied",
    "superseded": "replaced",
    "apply_failed": "apply_failed",
    "stale": "stale",
}
ASSISTANT_ACTIVITY_TOOL_EVENT_TYPES = {
    "assistant_workspace_tool_requested",
    "assistant_workspace_tool_completed",
    "assistant_workspace_tool_failed",
}
MAX_PENDING_CONTEXT_ITEMS = 8
MAX_BOUND_CONTEXT_CHARS = 4_000


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid4())


def _evidence_actor(actor: str) -> str:
    return "assistant" if actor == "ai_assistant" else actor


def _revision_creation_reason(
    actor: str,
    *,
    created_from_changeset_id: str | None,
) -> str:
    if created_from_changeset_id:
        return "changeset_apply"
    if actor == "system":
        return "system_seed"
    return "import"


def artifact_path(artifact: dict[str, Any]) -> str:
    latest = artifact.get("latest_revision")
    metadata = latest.get("metadata") if isinstance(latest, dict) else None
    return workspace_artifact_path(
        metadata if isinstance(metadata, dict) else None,
        artifact.get("title"),
    )


def _session_tenant_id(session_id: str) -> str:
    session = session_repository.get_session(session_id)
    if session is None:
        raise WorkspaceConflictError("session_not_found")
    return session.tenant_id


def _event(
    session_id: str,
    event_type: str,
    payload: dict[str, Any],
    *,
    producer: str,
) -> None:
    session_repository.append_events(
        session_id,
        [{"event_type": event_type, "payload": payload}],
        producer=producer,
    )


class CandidateWorkspaceService:
    def create_artifact(
        self,
        *,
        session_id: str,
        artifact_type: str,
        title: str,
        content: Any,
        created_by_actor: str,
        metadata: dict[str, Any] | None = None,
        status: str = "active",
        created_from_changeset_id: str | None = None,
    ) -> dict[str, Any]:
        tenant_id = _session_tenant_id(session_id)
        created_by_actor = _evidence_actor(created_by_actor)
        normalized_content, revision_format = workspace_canonical_write(
            deepcopy(content), metadata, {"artifact_type": artifact_type, "title": title})
        artifact_id = _uuid()
        revision_id = _uuid()
        now = _now_iso()
        revision = {
            "revision_id": revision_id,
            "tenant_id": tenant_id,
            "session_id": session_id,
            "artifact_id": artifact_id,
            "parent_revision_id": None,
            "revision_number": 1,
            "content": normalized_content,
            "content_hash": workspace_content_hash(normalized_content),
            "metadata": deepcopy(metadata or {}),
            "created_by_actor": created_by_actor,
            "created_by_subject": None,
            "creation_reason": _revision_creation_reason(
                created_by_actor,
                created_from_changeset_id=created_from_changeset_id,
            ),
            "created_from_changeset_id": created_from_changeset_id,
            "client_save_id": None,
            "content_purged_at": None,
            "format": revision_format,
            "created_at": now,
        }
        artifact = {
            "artifact_id": artifact_id,
            "tenant_id": tenant_id,
            "session_id": session_id,
            "artifact_type": artifact_type,
            "title": title,
            "status": status,
            "latest_revision_id": revision_id,
            "created_by_actor": created_by_actor,
            "created_at": now,
            "updated_at": now,
        }
        store.candidate_workspace_artifacts[artifact_id] = artifact
        store.candidate_workspace_artifact_revisions[revision_id] = revision
        return self._with_latest_revision(artifact)

    def append_revision(
        self,
        *,
        artifact_id: str,
        base_revision_id: str,
        content: Any,
        created_by_actor: str,
        metadata: dict[str, Any] | None = None,
        created_from_changeset_id: str | None = None,
    ) -> dict[str, Any]:
        artifact = self.get_artifact(artifact_id)
        created_by_actor = _evidence_actor(created_by_actor)
        latest = artifact["latest_revision"]
        latest_format = writable_workspace_format(artifact, latest)
        normalized_content = _normalized_workspace_content(content)
        if artifact["status"] in READ_ONLY_ARTIFACT_STATUSES:
            raise WorkspacePermissionError("artifact_read_only")
        if artifact["latest_revision_id"] != base_revision_id:
            raise WorkspaceConflictError("stale_base_revision")

        if latest_format == "source_html_v1":
            raise WorkspacePermissionError("artifact_read_only")
        if latest_format in ("deck_html_v1", "output_html_v1"):
            metadata = {**latest.get("metadata", {}), **(metadata or {}), "content_mode": latest_format}
        normalized_content, revision_format = workspace_canonical_write(normalized_content, metadata, artifact)
        revision_id = _uuid()
        now = _now_iso()
        revision = {
            "revision_id": revision_id,
            "tenant_id": artifact["tenant_id"],
            "session_id": artifact["session_id"],
            "artifact_id": artifact_id,
            "parent_revision_id": base_revision_id,
            "revision_number": int(latest["revision_number"]) + 1,
            "content": normalized_content,
            "content_hash": workspace_content_hash(normalized_content),
            "metadata": deepcopy(metadata or {}),
            "created_by_actor": created_by_actor,
            "created_by_subject": None,
            "creation_reason": _revision_creation_reason(
                created_by_actor,
                created_from_changeset_id=created_from_changeset_id,
            ),
            "created_from_changeset_id": created_from_changeset_id,
            "client_save_id": None,
            "content_purged_at": None,
            "format": revision_format,
            "created_at": now,
        }
        store.candidate_workspace_artifact_revisions[revision_id] = revision
        updated = {
            **artifact,
            "latest_revision_id": revision_id,
            "updated_at": now,
        }
        updated.pop("latest_revision", None)
        store.candidate_workspace_artifacts[artifact_id] = updated
        return self._with_latest_revision(updated)

    def save_candidate_revision(
        self,
        *,
        tenant_id: str,
        session_id: str,
        candidate_id: str,
        artifact_id: str,
        base_revision_id: str,
        base_content_hash: str | None,
        content: str | None,
        client_save_id: str,
        **save_body: Any,
    ) -> dict[str, Any]:
        # The store requires one save body.
        try:
            saved_revision_id = store.save_candidate_workspace_revision(
                tenant_id=tenant_id,
                session_id=session_id,
                candidate_id=candidate_id,
                artifact_id=artifact_id,
                base_revision_id=base_revision_id,
                base_content_hash=base_content_hash,
                content=content,
                client_save_id=client_save_id,
                **save_body,
            )
        except CandidateWorkspaceSaveError as exc:
            if exc.code in {"artifact_read_only", "artifact_type_unsupported"}:
                raise WorkspacePermissionError(exc.code) from exc
            raise WorkspaceConflictError(
                exc.code,
                current_revision=exc.current_revision,
                deck_error=exc.deck_error,
            ) from exc
        artifact = store.candidate_workspace_artifacts.get(artifact_id)
        if artifact is None:
            raise WorkspaceConflictError("artifact_not_found")
        saved_revision = self.get_revision(saved_revision_id)
        artifact.update(
            latest_revision_id=saved_revision_id,
            latest_revision=saved_revision,
            updated_at=saved_revision["created_at"],
        )
        return {"artifact": artifact}

    def restore_candidate_revision(
        self, *, tenant_id: str, session_id: str, candidate_id: str,
        artifact_id: str, revision_id: str, base_revision_id: str,
        base_content_hash: str, client_save_id: str,
    ) -> dict[str, Any]:
        try:
            store.save_candidate_workspace_revision(
                tenant_id=tenant_id, session_id=session_id, candidate_id=candidate_id,
                artifact_id=artifact_id, base_revision_id=base_revision_id,
                base_content_hash=base_content_hash, client_save_id=client_save_id,
                content=None, restored_from_revision_id=revision_id,
            )
        except CandidateWorkspaceSaveError as exc:
            raise WorkspaceConflictError(exc.code, current_revision=exc.current_revision) from exc
        return {"artifact": self.get_artifact(artifact_id)}

    def record_candidate_save_conflict(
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
        store.record_candidate_workspace_save_conflict(
            tenant_id=tenant_id,
            session_id=session_id,
            candidate_id=candidate_id,
            artifact_id=artifact_id,
            base_revision_id=base_revision_id,
            base_content_hash=base_content_hash,
            client_save_id=client_save_id,
        )

    def get_revision(self, revision_id: str) -> dict[str, Any]:
        revision = store.candidate_workspace_artifact_revisions.get(revision_id)
        if revision is None:
            raise WorkspaceConflictError("revision_not_found")
        return deepcopy(revision)

    def list_revisions(
        self,
        artifact_id: str,
        *,
        session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        artifact = self.get_artifact(artifact_id)
        if session_id is not None and artifact["session_id"] != session_id:
            raise WorkspaceConflictError("artifact_not_found")
        return [
            deepcopy(revision)
            for revision in store.list_candidate_workspace_artifact_revisions(artifact["artifact_id"])
            if str(revision.get("session_id")) == artifact["session_id"]
            and str(revision.get("tenant_id")) == artifact["tenant_id"]
        ]

    def get_artifact(self, artifact_id: str) -> dict[str, Any]:
        artifact = store.candidate_workspace_artifacts.get(artifact_id)
        if artifact is None:
            raise WorkspaceConflictError("artifact_not_found")
        return self._with_latest_revision(artifact)

    def list_artifacts(self, session_id: str) -> list[dict[str, Any]]:
        from app.repositories.workspace_poll import list_workspace_artifacts

        return list_workspace_artifacts(str(session_id))

    def append_message(
        self,
        *,
        session_id: str,
        role: str,
        body: str,
        created_by_actor: str,
        metadata: dict[str, Any] | None = None,
        created_by_subject: str | None = None,
    ) -> dict[str, Any]:
        created_by_actor = _evidence_actor(created_by_actor)
        if role not in VALID_MESSAGE_ROLES:
            raise WorkspaceError("invalid_message_role")
        if not str(body or "").strip():
            raise WorkspaceError("message_body_required")
        tenant_id = _session_tenant_id(session_id)
        message_metadata = deepcopy(metadata or {})
        context_item_ids = self._message_context_item_ids(
            role=role,
            metadata=message_metadata,
            created_by_subject=created_by_subject,
        )
        if context_item_ids:
            pending = {
                item["context_item_id"]: item
                for item in store.list_candidate_workspace_context_items(
                    tenant_id=tenant_id,
                    session_id=session_id,
                    created_by_subject=str(created_by_subject),
                    pending_only=True,
                )
            }
            if any(context_item_id not in pending for context_item_id in context_item_ids):
                raise WorkspaceConflictError(
                    "candidate_workspace_context_unavailable"
                )
            resolved_length = sum(
                len(self._resolve_context_item(pending[context_item_id])["resolved_quote"])
                for context_item_id in context_item_ids
            )
            if resolved_length > MAX_BOUND_CONTEXT_CHARS:
                raise WorkspaceConflictError(
                    "candidate_workspace_context_too_large"
                )
        interaction_type = message_metadata.get("interaction_type")
        allowed_interactions = (
            CANDIDATE_MESSAGE_INTERACTIONS
            if role == "candidate"
            else ASSISTANT_MESSAGE_INTERACTIONS
        )
        if interaction_type not in allowed_interactions or (
            interaction_type == "starting_suggestion" and body not in PLATFORM_AUTHORED_PROMPTS
        ):
            raise WorkspaceConflictError(
                "candidate_workspace_message_interaction_invalid"
            )
        if message_metadata.get("interaction_type") == "question_answer":
            validate_question_answer(
                session_id=session_id,
                tenant_id=tenant_id,
                role=role,
                body=str(body),
                metadata=message_metadata,
            )
        message_id = _uuid()
        payload: dict[str, Any] = {}
        if interaction_type is not None:
            payload["interaction_type"] = interaction_type
        if role == "candidate":
            session = session_repository.get_session(session_id)
            policy = session.policy if isinstance(session.policy, dict) else {}
            if policy.get("raw_content_opt_in"):
                # Capture the API body limit and mark any longer internal request.
                payload["body"] = str(body)[:4000]
                if len(str(body)) > 4000:
                    payload["body_truncated"] = True
        try:
            message = store.append_candidate_workspace_message(
                session_id=session_id,
                message_id=message_id,
                role=role,
                body=str(body),
                metadata=message_metadata,
                created_by_actor=created_by_actor,
                created_at=datetime.now(timezone.utc),
                created_by_subject=created_by_subject,
                context_item_ids=context_item_ids,
                question_message_id=(
                    message_metadata.get("question_message_id")
                    if interaction_type == "question_answer"
                    else None
                ),
                event_payload=payload,
            )
        except (
            CandidateWorkspaceContextError,
            CandidateWorkspaceMessageConflictError,
        ) as exc:
            raise WorkspaceConflictError(str(exc)) from exc
        return deepcopy(message)

    def append_assistant_reply_with_completion(
        self,
        *,
        session_id: str,
        body: str,
        metadata: dict[str, Any],
        assistant_evidence_event: dict[str, Any],
        terminal_payload: dict[str, Any],
        terminal_producer_event_id: str,
        guard: Callable[[list[dict[str, Any]]], None],
    ) -> dict[str, Any]:
        """Persist an assistant reply and its turn terminal in one transaction.

        Mirrors ``append_message`` for the assistant reply case but fuses the
        ``assistant_turn_completed`` terminal into the same guarded write, so a
        cancel racing the persist yields either a durable reply with its
        completion or a cancelled turn with neither — never an orphaned reply
        ahead of the cancelled outcome. ``guard`` runs under the session row
        lock; raising from it rolls the whole batch back.
        """
        if not str(body or "").strip():
            raise WorkspaceError("message_body_required")
        message_metadata = deepcopy(metadata or {})
        interaction_type = message_metadata.get("interaction_type")
        if interaction_type not in ASSISTANT_MESSAGE_INTERACTIONS:
            raise WorkspaceConflictError(
                "candidate_workspace_message_interaction_invalid"
            )
        message_id = _uuid()
        terminal_event = {
            "event_type": "assistant_turn_completed",
            "payload": {**terminal_payload, "assistant_message_id": message_id},
            "producer_event_id": terminal_producer_event_id,
        }
        try:
            message = store.append_candidate_workspace_assistant_reply(
                session_id=session_id,
                message_id=message_id,
                body=str(body),
                metadata=message_metadata,
                created_at=datetime.now(timezone.utc),
                assistant_evidence_event=assistant_evidence_event,
                turn_completed_event=terminal_event,
                guard=guard,
            )
        except (
            CandidateWorkspaceContextError,
            CandidateWorkspaceMessageConflictError,
        ) as exc:
            raise WorkspaceConflictError(str(exc)) from exc
        return deepcopy(message)

    @staticmethod
    def _message_context_item_ids(
        *,
        role: str,
        metadata: dict[str, Any],
        created_by_subject: str | None,
    ) -> list[str]:
        raw = metadata.get("context_item_ids")
        if raw is None:
            return []
        if (
            role != "candidate"
            or not created_by_subject
            or not isinstance(raw, list)
            or not raw
            or len(raw) > MAX_PENDING_CONTEXT_ITEMS
            or any(
                not isinstance(item, str) or not item.strip() or len(item) > 100
                for item in raw
            )
            or len(set(raw)) != len(raw)
        ):
            raise WorkspaceConflictError(
                "candidate_workspace_message_context_invalid"
            )
        return list(raw)

    def create_context_item(
        self,
        *,
        tenant_id: str,
        session_id: str,
        candidate_id: str,
        context_item_id: str,
        source_kind: str,
        source_id: str,
        source_revision_id: str | None,
        source_content_hash: str,
        segments: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if (
            source_kind not in {"artifact_revision", "assistant_message"}
            or (source_kind == "artifact_revision")
            != (source_revision_id is not None)
            or not segments
            or len(segments) > MAX_CONTEXT_SEGMENTS
        ):
            raise WorkspaceConflictError(
                "candidate_workspace_context_source_invalid"
            )
        candidate = {
            "tenant_id": tenant_id,
            "session_id": session_id,
            "context_item_id": context_item_id,
            "created_by_subject": candidate_id,
            "source_kind": source_kind,
            "source_id": source_id,
            "source_revision_id": source_revision_id,
            "source_content_hash": source_content_hash,
            "segments": deepcopy(segments),
            "created_at": _now_iso(),
            "removed_at": None,
            "consumed_by_request_message_id": None,
        }
        resolved = self._resolve_context_item(candidate)
        if len(resolved["resolved_quote"]) > MAX_BOUND_CONTEXT_CHARS:
            raise WorkspaceConflictError("candidate_workspace_context_too_large")
        # A source quote is stored normalized, with its server-derived quote_verified.
        segments = resolved.get("segments", segments)
        try:
            stored, created = store.create_candidate_workspace_context_item(
                tenant_id=tenant_id,
                session_id=session_id,
                context_item_id=context_item_id,
                created_by_subject=candidate_id,
                source_kind=source_kind,
                source_id=source_id,
                source_revision_id=source_revision_id,
                source_content_hash=source_content_hash,
                segments=segments,
                max_pending=MAX_PENDING_CONTEXT_ITEMS,
            )
        except CandidateWorkspaceContextError as exc:
            raise WorkspaceConflictError(str(exc)) from exc
        if created:
            _event(
                session_id,
                "context_added_to_chat",
                {
                    "context_item_id": context_item_id,
                    "source_kind": source_kind,
                    "source_id": source_id,
                    "source_revision_id": source_revision_id,
                    "segment_count": len(segments),
                    **({"quote_verified": segments[0]["quote_verified"]} if "quote_verified" in segments[0] else {}),
                },
                producer="candidate_workspace",
            )
        return candidate_context_view({**stored, **resolved})

    def list_pending_context_items(
        self,
        *,
        tenant_id: str,
        session_id: str,
        candidate_id: str,
    ) -> list[dict[str, Any]]:
        rows = store.list_candidate_workspace_context_items(
            tenant_id=tenant_id,
            session_id=session_id,
            created_by_subject=candidate_id,
            pending_only=True,
        )
        return [candidate_context_view({**row, **self._resolve_context_item(row)}) for row in rows]

    def remove_context_item(
        self,
        *,
        tenant_id: str,
        session_id: str,
        candidate_id: str,
        context_item_id: str,
    ) -> dict[str, Any]:
        try:
            row, changed = store.remove_candidate_workspace_context_item(
                tenant_id=tenant_id,
                session_id=session_id,
                context_item_id=context_item_id,
                created_by_subject=candidate_id,
            )
        except CandidateWorkspaceContextError as exc:
            raise WorkspaceConflictError(str(exc)) from exc
        if changed:
            _event(
                session_id,
                "context_removed",
                {"context_item_id": context_item_id},
                producer="candidate_workspace",
            )
        return candidate_context_view({**row, **self._resolve_context_item(row)})

    def resolve_bound_message_context(
        self,
        *,
        session_id: str,
        tenant_id: str,
        request_message_id: str,
    ) -> dict[str, Any]:
        request_message = self.get_message(request_message_id)
        metadata = request_message.get("metadata")
        context_item_ids = (
            metadata.get("context_item_ids")
            if isinstance(metadata, dict)
            else None
        )
        if context_item_ids is None:
            return {"prompt_text": "", "manifest": []}
        session = session_repository.get_session(session_id)
        candidate_id = str(session.candidate_id) if session is not None else ""
        if (
            str(request_message.get("tenant_id")) != tenant_id
            or str(request_message.get("session_id")) != str(session_id)
            or request_message.get("role") != "candidate"
            or not candidate_id
            or not isinstance(context_item_ids, list)
            or not context_item_ids
        ):
            raise WorkspaceConflictError(
                "candidate_workspace_context_binding_invalid"
            )
        rows = store.list_candidate_workspace_context_items(
            tenant_id=tenant_id,
            session_id=session_id,
            created_by_subject=candidate_id,
            consumed_by_request_message_id=request_message_id,
        )
        rows_by_id = {row["context_item_id"]: row for row in rows}
        if set(rows_by_id) != set(context_item_ids) or len(rows) != len(context_item_ids):
            raise WorkspaceConflictError(
                "candidate_workspace_context_binding_invalid"
            )
        resolved = [
            {**rows_by_id[context_item_id], **self._resolve_context_item(rows_by_id[context_item_id])}
            for context_item_id in context_item_ids
        ]
        prompt_text = "\n\n".join(
            f"[Workspace source: {item['source_label']}]\n{item.get('prompt_quote', item['resolved_quote'])}"
            for item in resolved
        )
        if len(prompt_text) > MAX_BOUND_CONTEXT_CHARS + 1_000:
            raise WorkspaceConflictError("candidate_workspace_context_too_large")
        return {
            "prompt_text": prompt_text,
            "manifest": [
                {
                    "context_item_id": item["context_item_id"],
                    "source_kind": item["source_kind"],
                    "source_id": item["source_id"],
                    "source_revision_id": item["source_revision_id"],
                    "source_content_hash": item["source_content_hash"],
                    "segment_quote_sha256": [
                        segment["quote_sha256"] for segment in item["segments"]
                    ],
                }
                for item in resolved
            ],
        }

    # Kept on the service for its callers and the characterization tests.
    _resolve_context_item = staticmethod(resolve_context_item)

    def list_messages(self, session_id: str) -> list[dict[str, Any]]:
        messages = [
            deepcopy(message)
            for message in store.candidate_workspace_messages.values_where(session_id=str(session_id))
        ]
        return sorted(messages, key=lambda item: int(item.get("seq") or 0))

    def get_message(self, message_id: str) -> dict[str, Any]:
        message = store.candidate_workspace_messages.get(message_id)
        if message is None:
            raise WorkspaceConflictError("request_message_not_found")
        return deepcopy(message)

    def conversation_items(
        self,
        session_id: str,
        *,
        tenant_id: str,
        session: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from app.projections import StreamSliceError, load_stream_slice
        from app.services.candidate_workspace_turn.errors import (
            CandidateWorkspaceAssistantTurnError,
        )
        from app.services.candidate_workspace_turn.lifecycle import (
            settle_orphaned_assistant_turn,
        )
        from app.services.candidate_workspace_turn.progress_view import turn_progress

        try:
            stream = load_stream_slice(session_id, tenant_id=tenant_id)
        except StreamSliceError as exc:
            raise WorkspaceConflictError("candidate_workspace_conversation_malformed") from exc

        if session is None:
            row = session_repository.get_session(session_id)
            session = {"candidate_id": row.candidate_id, "policy": row.policy, "_instrument_snapshot": row.instrument_snapshot} if row is not None else {}
        session_candidate_id = str(session.get("candidate_id") or "").strip()
        if not session_candidate_id:
            raise WorkspaceConflictError("candidate_workspace_conversation_malformed")
        assistant_persona = (session.get("_instrument_snapshot") or {}).get("assistant_persona")
        raw_mode = str((session.get("policy") or {}).get("assistant_mode", "assessment")).strip().lower()
        assistant_mode = raw_mode if raw_mode in {"practice", "assessment_ai_assisted"} else "assessment"

        artifacts = self.list_artifacts(session_id)
        artifacts_by_id = {
            str(artifact["artifact_id"]): artifact for artifact in artifacts
        }
        artifact_paths = {artifact_path(artifact) for artifact in artifacts}
        messages = {str(row["message_id"]): row for row in stream.messages}
        changesets = {str(row["changeset_id"]): row for row in stream.change_sets}
        message_events: dict[str, dict[str, Any]] = {}
        created_events: dict[str, dict[str, Any]] = {}
        completed_links: dict[str, tuple[str, int, int]] = {}
        requested_positions: dict[str, list[int]] = {}
        chat_opened_events: dict[str, dict[str, Any]] = {}
        assistant_turn_starts: dict[str, tuple[str, dict[str, Any]]] = {}
        assistant_turn_terminals: dict[str, tuple[str, dict[str, Any]]] = {}
        assistant_turn_failures: dict[str, tuple[str, dict[str, Any]]] = {}
        assistant_retry_claims: dict[str, tuple[str, str, dict[str, Any]]] = {}
        retry_claims_by_new_turn: dict[str, str] = {}
        assistant_tool_events: dict[str, list[dict[str, Any]]] = {}
        assistant_failure_items: list[dict[str, Any]] = []

        def malformed() -> None:
            raise WorkspaceConflictError("candidate_workspace_conversation_malformed")

        def payload_string(payload: dict[str, Any], key: str) -> str:
            value = payload.get(key)
            if not isinstance(value, str) or not value.strip():
                malformed()
            return value.strip()

        def require_candidate_message(message_id: str) -> dict[str, Any]:
            message = messages.get(message_id)
            if message is None:
                malformed()
            if (
                message.get("role") != "candidate"
                or message.get("created_by_actor") != "candidate"
            ):
                malformed()
            return message

        for event in stream.events:
            event_type = event["event_type"]
            payload = event["payload"]
            position = int(event["stream_position"])
            if event_type == "workspace_message_appended":
                message_id = payload_string(payload, "message_id")
                message = messages.get(message_id)
                if (
                    message is None
                    or message_id in message_events
                    or payload.get("role") != message.get("role")
                    or payload.get("seq") != message.get("seq")
                ):
                    malformed()
                message_events[message_id] = event
                continue
            if event_type == "assistant_turn_started":
                request_message_id = payload_string(payload, "request_message_id")
                assistant_turn_id = payload_string(payload, "assistant_turn_id")
                candidate_id = payload_string(payload, "candidate_id")
                require_candidate_message(request_message_id)
                if (
                    candidate_id != session_candidate_id
                    or assistant_turn_id in assistant_turn_starts
                ):
                    malformed()
                assistant_turn_starts[assistant_turn_id] = (
                    request_message_id,
                    event,
                )
                continue
            if event_type in ASSISTANT_ACTIVITY_TOOL_EVENT_TYPES:
                request_message_id = payload_string(payload, "request_message_id")
                assistant_turn_id = payload_string(payload, "assistant_turn_id")
                payload_string(payload, "assistant_tool_invocation_id")
                payload_string(payload, "provider_tool_call_id")
                payload_string(payload, "tool_name")
                step_index = payload.get("step_index")
                started = assistant_turn_starts.get(assistant_turn_id)
                if (
                    started is None
                    or started[0] != request_message_id
                    or int(started[1]["stream_position"]) >= position
                    or type(step_index) is not int
                    or step_index < 0
                ):
                    malformed()
                assistant_tool_events.setdefault(assistant_turn_id, []).append(event)
                continue
            if event_type == "assistant_turn_cancelled":
                request_message_id = payload_string(payload, "request_message_id")
                assistant_turn_id = payload_string(payload, "assistant_turn_id")
                payload_string(payload, "cancelled_at")
                stage = payload_string(payload, "stage")
                require_candidate_message(request_message_id)
                started = assistant_turn_starts.get(assistant_turn_id)
                valid_start = stage == "pre_start" and started is None
                # A pre_start marker may legitimately coexist with a start at a
                # lower position: the cancel endpoint reads unlocked, so a start
                # can commit between that read and the guarded marker append.
                # Do not tighten this into a stage re-check.
                if started is not None:
                    valid_start = (
                        started[0] == request_message_id
                        and int(started[1]["stream_position"]) < position
                    )
                if (
                    not valid_start
                    or assistant_turn_id in assistant_turn_terminals
                    or stage
                    not in {
                        "pre_start",
                        "before_model_call",
                        "before_tool_step",
                        "before_changeset_prepare",
                        "before_reply_persist",
                        "endpoint",
                    }
                ):
                    malformed()
                assistant_turn_terminals[assistant_turn_id] = (
                    request_message_id,
                    event,
                )
                continue
            if event_type == "assistant_turn_failed":
                request_message_id = payload_string(payload, "request_message_id")
                assistant_turn_id = payload_string(payload, "assistant_turn_id")
                error_code = payload_string(payload, "error_code")
                require_candidate_message(request_message_id)
                started = assistant_turn_starts.get(assistant_turn_id)
                if (
                    started is None
                    or started[0] != request_message_id
                    or int(started[1]["stream_position"]) >= position
                    or assistant_turn_id in assistant_turn_terminals
                    or len(error_code) > 64
                    or re.fullmatch(r"[a-z0-9_]+", error_code) is None
                ):
                    malformed()
                assistant_turn_terminals[assistant_turn_id] = (
                    request_message_id,
                    event,
                )
                assistant_turn_failures[assistant_turn_id] = (
                    request_message_id,
                    event,
                )
                assistant_failure_items.append(
                    {
                        "kind": "assistant_failure",
                        "stream_position": position,
                        "occurred_at": event["occurred_at"],
                        "request_message_id": request_message_id,
                        "assistant_turn_id": assistant_turn_id,
                        "error_code": error_code,
                        "can_retry": False,
                    }
                )
                continue
            if event_type == "assistant_turn_completed":
                request_message_id = payload_string(payload, "request_message_id")
                assistant_turn_id = payload_string(payload, "assistant_turn_id")
                require_candidate_message(request_message_id)
                started = assistant_turn_starts.get(assistant_turn_id)
                if (
                    started is None
                    or started[0] != request_message_id
                    or int(started[1]["stream_position"]) >= position
                    or assistant_turn_id in assistant_turn_terminals
                    or (
                        "note" in payload
                        and (
                            payload.get("outcome_kind") != "change_set"
                            or not isinstance(payload.get("note"), str)
                            or not str(payload["note"]).strip()
                        )
                    )
                ):
                    malformed()
                assistant_turn_terminals[assistant_turn_id] = (
                    request_message_id,
                    event,
                )
                continue
            if event_type == "assistant_turn_retry_requested":
                request_message_id = payload_string(payload, "request_message_id")
                retry_of_turn_id = payload_string(
                    payload,
                    "retry_of_assistant_turn_id",
                )
                assistant_turn_id = payload_string(payload, "assistant_turn_id")
                candidate_id = payload_string(payload, "candidate_id")
                require_candidate_message(request_message_id)
                failed = assistant_turn_failures.get(retry_of_turn_id)
                if (
                    candidate_id != session_candidate_id
                    or failed is None
                    or failed[0] != request_message_id
                    or int(failed[1]["stream_position"]) >= position
                    or retry_of_turn_id == assistant_turn_id
                    or retry_of_turn_id in assistant_retry_claims
                    or assistant_turn_id in retry_claims_by_new_turn
                ):
                    malformed()
                assistant_retry_claims[retry_of_turn_id] = (
                    request_message_id,
                    assistant_turn_id,
                    event,
                )
                retry_claims_by_new_turn[assistant_turn_id] = retry_of_turn_id
                continue
            if event_type == "assistant_changeset_prepare_requested":
                request_message_id = payload_string(payload, "request_message_id")
                require_candidate_message(request_message_id)
                requested_positions.setdefault(request_message_id, []).append(position)
                continue
            if event_type == "assistant_changeset_prepare_completed":
                request_message_id = payload_string(payload, "request_message_id")
                changeset_id = payload_string(payload, "changeset_id")
                require_candidate_message(request_message_id)
                earlier_requests = [
                    requested_position
                    for requested_position in requested_positions.get(request_message_id, [])
                    if requested_position < position
                ]
                if changeset_id in completed_links or not earlier_requests:
                    malformed()
                completed_links[changeset_id] = (
                    request_message_id,
                    max(earlier_requests),
                    position,
                )
                continue
            if event_type == "assistant_changeset_prepare_failed":
                request_message_id = payload_string(payload, "request_message_id")
                error_code = payload_string(payload, "error_code")
                require_candidate_message(request_message_id)
                earlier_requests = [
                    requested_position
                    for requested_position in requested_positions.get(request_message_id, [])
                    if requested_position < position
                ]
                if (
                    len(error_code) > 64
                    or re.fullmatch(r"[a-z0-9_]+", error_code) is None
                    or not earlier_requests
                ):
                    malformed()
                continue
            if event_type == "changeset_created":
                changeset_id = payload_string(payload, "changeset_id")
                if changeset_id not in changesets or changeset_id in created_events:
                    malformed()
                created_events[changeset_id] = event
                continue
            if event_type == "changeset_chat_opened":
                changeset_id = payload_string(payload, "changeset_id")
                if changeset_id not in changesets:
                    malformed()
                chat_opened_events.setdefault(changeset_id, event)

        if set(message_events) != set(messages):
            malformed()
        if set(created_events) != set(changesets) or set(completed_links) != set(changesets):
            malformed()
        starts_by_request: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for assistant_turn_id, (request_message_id, start_event) in (
            assistant_turn_starts.items()
        ):
            starts_by_request.setdefault(request_message_id, []).append(
                (assistant_turn_id, start_event)
            )
        for starts in starts_by_request.values():
            starts.sort(key=lambda item: int(item[1]["stream_position"]))
            if any(
                assistant_turn_id not in retry_claims_by_new_turn
                for assistant_turn_id, _start_event in starts[1:]
            ):
                malformed()
        for _failed_turn_id, (
            request_message_id,
            retry_turn_id,
            retry_event,
        ) in assistant_retry_claims.items():
            retry_start = assistant_turn_starts.get(retry_turn_id)
            if retry_start is not None and (
                retry_start[0] != request_message_id
                or int(retry_event["stream_position"])
                >= int(retry_start[1]["stream_position"])
            ):
                malformed()
        for request_message_id, positions in requested_positions.items():
            message_position = int(message_events[request_message_id]["stream_position"])
            if any(message_position >= request_position for request_position in positions):
                malformed()
        active_turns = [
            (assistant_turn_id, request_message_id, start_event)
            for assistant_turn_id, (request_message_id, start_event) in (
                assistant_turn_starts.items()
            )
            if assistant_turn_id not in assistant_turn_terminals
        ]
        if len(active_turns) > 1:
            malformed()
        try:
            if active_turns and settle_orphaned_assistant_turn(UUID(session_id), active_turns[0][2]):
                return self.conversation_items(session_id, tenant_id=tenant_id, session=session)
        except CandidateWorkspaceAssistantTurnError:
            malformed()
        active_turn: dict[str, Any] | None = None
        if active_turns:
            assistant_turn_id, request_message_id, start_event = active_turns[0]
            active_turn = {
                "request_message_id": request_message_id,
                "assistant_turn_id": assistant_turn_id,
                "started_at": start_event["occurred_at"],
            }
            retry_of_assistant_turn_id = retry_claims_by_new_turn.get(
                assistant_turn_id
            )
            if retry_of_assistant_turn_id is not None:
                active_turn["retry_of_assistant_turn_id"] = (
                    retry_of_assistant_turn_id
                )
        items: list[dict[str, Any]] = [
            {
                "kind": "message",
                "stream_position": int(message_events[message_id]["stream_position"]),
                "occurred_at": message_events[message_id]["occurred_at"],
                "message": deepcopy(message),
            }
            for message_id, message in messages.items()
        ]
        latest_terminal_position_by_request: dict[str, int] = {}
        for request_message_id, terminal_event in assistant_turn_terminals.values():
            terminal_position = int(terminal_event["stream_position"])
            latest_terminal_position_by_request[request_message_id] = max(
                terminal_position,
                latest_terminal_position_by_request.get(request_message_id, 0),
            )
        for item in assistant_failure_items:
            item["can_retry"] = (
                int(item["stream_position"])
                == latest_terminal_position_by_request[item["request_message_id"]]
                and item["assistant_turn_id"] not in assistant_retry_claims
            )
        changed_artifacts: dict[str, list[dict[str, Any]]] = {}
        for revision in stream.artifact_revisions:
            changeset_id = revision.get("created_from_changeset_id")
            if (
                changeset_id not in changesets
                or revision.get("tenant_id") != tenant_id
                or str(revision.get("session_id")) != session_id
            ):
                continue
            artifact = artifacts_by_id[revision["artifact_id"]]
            changed_artifacts.setdefault(changeset_id, []).append({
                "artifact_id": artifact["artifact_id"],
                "path": artifact_path({**artifact, "latest_revision": revision}),
                "created": revision.get("parent_revision_id") is None,
            })
        for changeset_id, changeset in changesets.items():
            created_event = created_events[changeset_id]
            request_message_id, request_position, completed_position = completed_links[changeset_id]
            message_position = int(message_events[request_message_id]["stream_position"])
            created_position = int(created_event["stream_position"])
            if not message_position < request_position < created_position < completed_position:
                malformed()
            status = str(changeset.get("status") or "")
            display_state = CONVERSATION_DISPLAY_STATES.get(status)
            if display_state is None:
                malformed()
            chat_event = chat_opened_events.get(changeset_id)
            if status == "pending" and chat_event is not None:
                display_state = "discussion_open"
            item = {
                "kind": "change_set",
                "stream_position": int(created_event["stream_position"]),
                "occurred_at": created_event["occurred_at"],
                "request_message_id": request_message_id,
                "display_state": display_state,
                "chat_opened_at": chat_event["occurred_at"] if chat_event is not None else None,
                "changeset": deepcopy(changeset),
                "changed_artifacts": sorted(changed_artifacts.get(changeset_id, []), key=lambda item: item["path"]),
            }
            note = changeset.get("note")
            if note is not None:
                if not isinstance(note, str) or not note.strip():
                    malformed()
                item["note"] = note
            items.append(item)
        items.extend(assistant_failure_items)
        turn_items, live_progress = turn_progress(
            stream, assistant_turn_starts, assistant_turn_terminals, active_turn,
            tool_events=assistant_tool_events, label_context={
                "artifacts_by_id": artifacts_by_id, "artifact_paths": artifact_paths,
                "assistant_mode": assistant_mode, "assistant_persona": assistant_persona,
            },
        )
        items.extend(turn_items)
        return {
            "items": sorted(items, key=lambda item: int(item["stream_position"])),
            "active_turn": active_turn,
            # The live entry the active turn's progress used; the endpoint keys its validator on it.
            "live_progress": live_progress,
        }

    def session_progress(
        self,
        session_id: str,
        *,
        flow_config: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        session = session_repository.get_session(session_id)
        if session is None:
            raise WorkspaceConflictError("session_not_found")
        from app.projections import load_stream_slice, session_progress
        from app.services.instrument_snapshot import (
            InstrumentSnapshotError,
            require_instrument_snapshot,
        )

        stream = load_stream_slice(session_id, tenant_id=session.tenant_id)
        if flow_config is None:
            try:
                flow_config = dict(
                    require_instrument_snapshot(session.instrument_snapshot)[
                        "flow_config"
                    ]
                )
            except InstrumentSnapshotError as exc:
                raise WorkspaceConflictError(str(exc)) from exc
        return session_progress(stream, session=session, flow_config=flow_config)

    def session_time_remaining_minutes(
        self, session_id: str, *, session: Any = None, events: list[dict] | None = None,
    ) -> int | None:
        if session is None:
            session = session_repository.get_session(session_id)
        if session is None:
            raise WorkspaceConflictError("session_not_found")
        policy = session.get("policy") if isinstance(session, dict) else session.policy
        policy = policy if isinstance(policy, dict) else {}
        if "time_limit_minutes" not in policy or policy["time_limit_minutes"] is None:
            return None
        time_limit_minutes = policy["time_limit_minutes"]
        if type(time_limit_minutes) is not int or time_limit_minutes <= 0:
            raise WorkspaceConflictError("candidate_workspace_time_limit_invalid")

        if events is None:
            events = session_repository.list_events(session_id)
        started_event = next(
            (
                event
                for event in scoring_evidence_projection(events)
                if event.get("event_type") == "session_started"
            ),
            None,
        )
        if started_event is None:
            raise WorkspaceConflictError("candidate_workspace_session_started_missing")
        occurred_at = started_event.get("occurred_at")
        try:
            if isinstance(occurred_at, datetime):
                started_at = occurred_at
            elif isinstance(occurred_at, str) and occurred_at.strip():
                started_at = datetime.fromisoformat(occurred_at)
            else:
                raise ValueError("occurred_at missing")
            if started_at.tzinfo is None or started_at.utcoffset() is None:
                started_at = started_at.replace(tzinfo=timezone.utc)
        except (TypeError, ValueError) as exc:
            raise WorkspaceConflictError(
                "candidate_workspace_session_started_malformed"
            ) from exc

        anchor_at = session_timebox_anchor(session, events=events)
        if anchor_at is None:
            return time_limit_minutes
        remaining_seconds = time_limit_minutes * 60 - (
            _now_utc() - anchor_at
        ).total_seconds()
        return max(0, math.ceil(remaining_seconds / 60))

    def create_staged_output(
        self,
        *,
        session_id: str,
        output_type: str,
        content: Any,
        created_by_actor: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        tenant_id = _session_tenant_id(session_id)
        created_by_actor = _evidence_actor(created_by_actor)
        staged_output_id = _uuid()
        staged = {
            "staged_output_id": staged_output_id,
            "tenant_id": tenant_id,
            "session_id": session_id,
            "output_type": output_type,
            "content": deepcopy(content),
            "metadata": deepcopy(metadata or {}),
            "status": "staged",
            "created_by_actor": created_by_actor,
            "created_at": _now_iso(),
        }
        store.candidate_workspace_staged_outputs[staged_output_id] = staged
        return deepcopy(staged)

    def get_staged_output(self, staged_output_id: str) -> dict[str, Any]:
        staged = store.candidate_workspace_staged_outputs.get(staged_output_id)
        if staged is None:
            raise WorkspaceConflictError("staged_output_not_found")
        return deepcopy(staged)


    def get_changeset(self, changeset_id: str) -> dict[str, Any]:
        changeset = store.candidate_workspace_change_sets.get(changeset_id)
        if changeset is None:
            raise WorkspaceConflictError("changeset_not_found")
        return deepcopy(changeset)

    def set_changeset_note(
        self,
        changeset_id: str,
        note: str,
    ) -> dict[str, Any]:
        changeset = self.get_changeset(changeset_id)
        normalized_note = note.strip() if isinstance(note, str) else ""
        if not normalized_note:
            raise WorkspaceConflictError("changeset_note_invalid")
        changeset["note"] = normalized_note
        store.candidate_workspace_change_sets[changeset_id] = changeset
        return self.get_changeset(changeset_id)


    def _with_latest_revision(self, artifact: dict[str, Any]) -> dict[str, Any]:
        output = deepcopy(artifact)
        latest_revision_id = output.get("latest_revision_id")
        output["latest_revision"] = (
            self.get_revision(str(latest_revision_id)) if latest_revision_id else None
        )
        return output


workspace_service = CandidateWorkspaceService()
