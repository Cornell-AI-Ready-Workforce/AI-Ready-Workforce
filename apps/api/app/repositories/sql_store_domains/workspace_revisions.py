from __future__ import annotations

import difflib
import json
from copy import deepcopy
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.formats import FormatError, canonical_write, resolve_format
from app.content.output_html_rules import MAX_BYTES as OUTPUT_MAX_BYTES
from app.events.registry import build_stream_events
from app.models.workspace import (
    CandidateWorkspaceArtifactModel,
    CandidateWorkspaceArtifactRevisionModel,
)
from app.models.events import (
    EventLogModel,
)
from app.repositories.session_reads import lock_session
from app.content.candidate_workspace_identity import (
    workspace_content_hash,
)
from app.schemas.documents import (
    is_document_v1,
)
from app.repositories.sql_store_domains.values import _now
from app.core.candidate_session import CANDIDATE_MUTABLE_SESSION_STATUSES
from app.repositories.sql_store_domains.workspace_content import (
    CANDIDATE_EDITABLE_ARTIFACT_STATUSES,
    candidate_direct_edit,
    candidate_save_shapes,
    _candidate_workspace_artifact_format,
    _revision_format,
)
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceSaveError
from app.repositories.sql_store_domains.workspace_transactions import (
    TRANSACTION_FORMATS,
    apply_transaction,
    transaction_element_ids,
)


class SQLWorkspaceRevisionsMixin:
    @staticmethod
    def _candidate_save_line_delta(before: str, after: str) -> tuple[int, int]:
        before_lines, after_lines = before.splitlines(), after.splitlines()
        added = 0
        removed = 0
        # ndiff also compares the characters of each replaced line pair, which takes seconds on a long rewrite.
        for tag, old_start, old_end, start, end in difflib.SequenceMatcher(None, before_lines, after_lines).get_opcodes():
            if tag == "equal":
                continue
            if not set(before_lines[old_start:old_end]).isdisjoint(after_lines[start:end]):
                break  # The matcher skips lines that repeat often. Only ndiff pairs those.
            added += end - start
            removed += old_end - old_start
        else:
            return added, removed
        added = 0
        removed = 0
        for line in difflib.ndiff(before_lines, after_lines):
            if line.startswith("+ "):
                added += 1
            elif line.startswith("- "):
                removed += 1
        return added, removed

    @staticmethod
    def _candidate_save_content_text(content: Any) -> str:
        if isinstance(content, str):
            return content
        if is_document_v1(content):
            blocks = content.get("blocks")
            if isinstance(blocks, list):
                return "\n".join(
                    str(block.get("text") or "")
                    for block in blocks
                    if isinstance(block, dict)
                )
        return json.dumps(content, ensure_ascii=False, sort_keys=True, default=str)

    @staticmethod
    def _candidate_save_content_bytes(content: Any) -> bytes:
        if isinstance(content, str):
            return content.encode("utf-8")
        return json.dumps(
            content,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")

    def save_candidate_workspace_revision(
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
        deck_ops: list[dict[str, Any]] | None = None,
        output_ops: list[dict[str, Any]] | None = None,
        restored_from_revision_id: str | None = None,
    ) -> str:
        """Append a candidate revision and emit evidence atomically."""
        bodies = (content, deck_ops, output_ops, restored_from_revision_id)
        if sum(value is not None for value in bodies) != 1:
            raise CandidateWorkspaceSaveError("candidate_save_body_invalid")
        ops = deck_ops if deck_ops is not None else output_ops
        reason = "candidate_restore" if restored_from_revision_id is not None else "candidate_save"
        request_body: dict[str, Any]
        if restored_from_revision_id is not None:
            request_body = {"save_type": "restore", "revision_id": restored_from_revision_id}
        elif content is not None:
            request_body = {"save_type": "text", "content": content}
        elif deck_ops is not None:
            request_body = {"save_type": "deck_transaction_v1", "ops": deck_ops}
        else:
            request_body = {"save_type": "output_transaction_v1", "ops": output_ops}
        request_hash = workspace_content_hash(
            {
                "base_revision_id": base_revision_id,
                "base_content_hash": base_content_hash,
                **request_body,
            }
        )
        with self._tenant_session_factory() as db:
            locked_session = lock_session(db, tenant_id, session_id)
            if locked_session is None or locked_session.candidate_id != candidate_id:
                raise CandidateWorkspaceSaveError("session_not_found")

            replay = db.execute(
                select(CandidateWorkspaceArtifactRevisionModel).where(
                    CandidateWorkspaceArtifactRevisionModel.tenant_id == tenant_id,
                    CandidateWorkspaceArtifactRevisionModel.session_id == session_id,
                    CandidateWorkspaceArtifactRevisionModel.client_save_id == client_save_id,
                )
            ).scalar_one_or_none()
            if replay is not None:
                target_revision = db.execute(select(CandidateWorkspaceArtifactRevisionModel).join(
                    CandidateWorkspaceArtifactModel,
                    CandidateWorkspaceArtifactModel.latest_revision_id == CandidateWorkspaceArtifactRevisionModel.revision_id,
                ).where(
                    CandidateWorkspaceArtifactModel.tenant_id == tenant_id,
                    CandidateWorkspaceArtifactModel.session_id == session_id,
                    CandidateWorkspaceArtifactModel.artifact_id == artifact_id,
                    CandidateWorkspaceArtifactRevisionModel.tenant_id == tenant_id,
                )).scalar_one_or_none()
                if target_revision is not None and resolve_format(None, {
                    "content": target_revision.content, "metadata": target_revision.metadata_json,
                    "format": target_revision.format,
                }).format_id == "document_v1":
                    raise CandidateWorkspaceSaveError("format_retired")
                if resolve_format(None, {"content": replay.content, "metadata": replay.metadata_json,
                                         "format": replay.format}).format_id == "document_v1":
                    raise CandidateWorkspaceSaveError("format_retired")
                if (
                    replay.creation_reason != reason
                    or replay.artifact_id != artifact_id
                    or replay.parent_revision_id != base_revision_id
                    or replay.created_by_subject != candidate_id
                ):
                    raise CandidateWorkspaceSaveError("client_save_id_conflict")
                saved_event = db.execute(
                    select(EventLogModel).where(
                        EventLogModel.tenant_id == tenant_id,
                        EventLogModel.session_id == session_id,
                        EventLogModel.producer_event_id
                        == f"artifact-save:{client_save_id}",
                    )
                ).scalar_one_or_none()
                if saved_event is None:
                    raise CandidateWorkspaceSaveError("candidate_save_evidence_missing")
                saved_request_hash = saved_event.payload.get("request_hash")
                if (
                    (base_content_hash is not None and saved_event.payload.get("before_content_hash") != base_content_hash)
                    or (
                        saved_request_hash is not None
                        and saved_request_hash != request_hash
                    )
                    or (
                        saved_request_hash is None
                        and (
                            content is None
                            or replay.content_hash
                            != workspace_content_hash(content)
                        )
                    )
                ):
                    raise CandidateWorkspaceSaveError("client_save_id_conflict")
                return replay.revision_id

            if locked_session.status not in CANDIDATE_MUTABLE_SESSION_STATUSES:
                raise CandidateWorkspaceSaveError(
                    "candidate_workspace_mutation_closed"
                )
            from app.repositories.session_clock import mutation_refusal
            from app.repositories.timebox_events import list_timebox_events

            events = list_timebox_events(session_id, db=db)
            if refusal := mutation_refusal(locked_session, events=events):
                raise CandidateWorkspaceSaveError(refusal)
            if restored_from_revision_id is None and not candidate_direct_edit(locked_session.policy):
                raise CandidateWorkspaceSaveError("direct_edit_not_available")

            artifact = db.execute(
                select(CandidateWorkspaceArtifactModel)
                .where(
                    CandidateWorkspaceArtifactModel.artifact_id == artifact_id,
                    CandidateWorkspaceArtifactModel.tenant_id == tenant_id,
                    CandidateWorkspaceArtifactModel.session_id == session_id,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if artifact is None:
                raise CandidateWorkspaceSaveError("artifact_not_found")
            current_revision = db.execute(
                select(CandidateWorkspaceArtifactRevisionModel).where(
                    CandidateWorkspaceArtifactRevisionModel.revision_id
                    == artifact.latest_revision_id,
                    CandidateWorkspaceArtifactRevisionModel.tenant_id == tenant_id,
                    CandidateWorkspaceArtifactRevisionModel.session_id == session_id,
                    CandidateWorkspaceArtifactRevisionModel.artifact_id == artifact_id,
                )
            ).scalar_one_or_none()
            if current_revision is None:
                raise CandidateWorkspaceSaveError("revision_not_found")
            if artifact.status not in CANDIDATE_EDITABLE_ARTIFACT_STATUSES:
                raise CandidateWorkspaceSaveError("artifact_read_only")
            if resolve_format(None, {"content": current_revision.content, "metadata": current_revision.metadata_json, "format": current_revision.format}).format_id == "document_v1":
                raise CandidateWorkspaceSaveError("format_retired")
            mode = (current_revision.metadata_json or {}).get("content_mode")
            # Sources are read-only whatever their artifact status, restores included.
            if mode == "source_html_v1":
                raise CandidateWorkspaceSaveError("artifact_read_only")
            serialized_current = (
                self.candidate_workspace_artifact_revisions._serialize_row(
                    current_revision
                )
            )
            if (
                current_revision.revision_id != base_revision_id
                or (base_content_hash is not None and current_revision.content_hash != base_content_hash)
            ):
                raise CandidateWorkspaceSaveError(
                    "stale_base_revision",
                    current_revision=serialized_current,
                )
            shapes = candidate_save_shapes(artifact, current_revision)
            if restored_from_revision_id is not None:
                source = db.execute(
                    select(CandidateWorkspaceArtifactRevisionModel).where(
                        CandidateWorkspaceArtifactRevisionModel.revision_id == restored_from_revision_id,
                        CandidateWorkspaceArtifactRevisionModel.tenant_id == tenant_id,
                        CandidateWorkspaceArtifactRevisionModel.session_id == session_id,
                        CandidateWorkspaceArtifactRevisionModel.artifact_id == artifact_id,
                    )
                ).scalar_one_or_none()
                if source is None:
                    raise CandidateWorkspaceSaveError("revision_not_found")
                if source.content_purged_at is not None or source.content is None or current_revision.content_purged_at is not None:
                    raise CandidateWorkspaceSaveError("artifact_content_purged")
                if source.content == current_revision.content:
                    raise CandidateWorkspaceSaveError("artifact_content_unchanged")
                new_content = deepcopy(source.content)
            elif ops is not None:
                save_type = request_body["save_type"]
                if save_type not in shapes:
                    raise CandidateWorkspaceSaveError("artifact_content_type_unsupported")
                new_content = apply_transaction(save_type, current_revision.content, ops)
                artifact_format = TRANSACTION_FORMATS[save_type]
            else:
                if not isinstance(current_revision.content, str) or content is None:
                    raise CandidateWorkspaceSaveError(
                        "artifact_content_type_unsupported"
                    )
                artifact_format = _candidate_workspace_artifact_format(artifact, current_revision)
                if "content" not in shapes:
                    raise CandidateWorkspaceSaveError("artifact_type_unsupported")
                if len(content) > 200_000:
                    raise CandidateWorkspaceSaveError("artifact_content_too_large")
                new_content = content
            try:
                if ops is None:
                    new_content = canonical_write(new_content, current_revision.metadata_json)[0]
            except DeckHTMLValidationError as exc:
                raise CandidateWorkspaceSaveError(f"deck_html_invalid:{exc.rule}") from exc
            except FormatError as exc:
                raise CandidateWorkspaceSaveError(str(exc)) from exc
            if new_content == current_revision.content:
                raise CandidateWorkspaceSaveError("artifact_content_unchanged")
            # An output's own validator bounds it at 1,048,576 bytes (H14).
            limit = OUTPUT_MAX_BYTES if mode == "output_html_v1" else 1_000_000
            if len(self._candidate_save_content_bytes(new_content)) > limit:
                raise CandidateWorkspaceSaveError("artifact_content_too_large")

            now = _now()
            revision_id = str(uuid4())
            new_hash = workspace_content_hash(new_content)
            revision_number = current_revision.revision_number + 1
            db.add(
                CandidateWorkspaceArtifactRevisionModel(
                    revision_id=revision_id,
                    tenant_id=tenant_id,
                    session_id=session_id,
                    artifact_id=artifact_id,
                    parent_revision_id=current_revision.revision_id,
                    revision_number=revision_number,
                    content=new_content,
                    content_hash=new_hash,
                    metadata_json=deepcopy(current_revision.metadata_json),
                    created_by_actor="candidate",
                    created_by_subject=candidate_id,
                    creation_reason=reason,
                    created_from_changeset_id=None,
                    client_save_id=client_save_id,
                    content_purged_at=None,
                    format=_revision_format(artifact.artifact_type, artifact.title, new_content,
                                            current_revision.metadata_json),
                    created_at=now,
                )
            )
            artifact.latest_revision_id = revision_id
            artifact.updated_at = now

            if restored_from_revision_id is None:
                added_lines, removed_lines = self._candidate_save_line_delta(
                    self._candidate_save_content_text(current_revision.content),
                    self._candidate_save_content_text(new_content),
                )
            save_events = build_stream_events(
                [
                    {
                        "event_type": "artifact_revision_restored" if restored_from_revision_id is not None else "artifact_revision_saved",
                        "payload": {
                            "artifact_id": artifact_id,
                            "revision_id": revision_id,
                            "restored_from_revision_id": restored_from_revision_id,
                            "before_content_hash": current_revision.content_hash,
                            "client_save_id": client_save_id,
                            "request_hash": request_hash,
                        } if restored_from_revision_id is not None else {
                            "actor_type": "candidate",
                            "candidate_subject": candidate_id,
                            "artifact_id": artifact_id,
                            "revision_id": revision_id,
                            "parent_revision_id": current_revision.revision_id,
                            "before_content_hash": current_revision.content_hash,
                            "after_content_hash": new_hash,
                            "revision_number": revision_number,
                            "creation_reason": "candidate_save",
                            "format": artifact_format,
                            "byte_delta": len(
                                self._candidate_save_content_bytes(new_content)
                            )
                            - len(
                                self._candidate_save_content_bytes(
                                    current_revision.content
                                )
                            ),
                            "added_lines": added_lines,
                            "removed_lines": removed_lines,
                            "client_save_id": client_save_id,
                            "request_hash": request_hash,
                            **({
                                "op_kinds": [op["kind"] for op in ops],
                                "element_ids": transaction_element_ids(ops),
                            } if ops is not None else {}),
                        },
                        "producer_event_id": f"artifact-save:{client_save_id}",
                    }
                ],
                producer="candidate_workspace",
            )
            self._append_candidate_workspace_tool_events(
                db,
                tenant_id=tenant_id,
                session_id=session_id,
                events=save_events,
            )
            db.commit()
            return revision_id
