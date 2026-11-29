from __future__ import annotations

import json
from copy import deepcopy
from typing import Any, Callable

from sqlalchemy import select

from app.events.envelope import StreamEvent
from app.events.registry import build_stream_events
from app.models.workspace import (
    CandidateWorkspaceArtifactRevisionModel,
    CandidateWorkspaceChangeSetModel,
)
from app.models.events import (
    EventLogModel,
)
from app.content.formats import FormatError
from app.content.candidate_workspace_identity import (
    tool_result_sha256,
)
from app.repositories.sql_store_domains.events import SQLEventMap
from app.repositories.sql_store_domains.values import _now
from app.repositories.sql_store_domains.workspace_errors import (
    CandidateWorkspaceApplyError,
    CandidateWorkspaceToolEffectError,
)


class SQLWorkspaceChangesetsMixin:
    def complete_candidate_workspace_changeset_tool_invocation(
        self,
        *,
        invocation_row: dict[str, Any],
        changeset_id: str,
        summary: str,
        rationale: str,
        operations: list[dict[str, Any]],
        supersede_pending: bool,
        instruction_length: int,
        compiled_sha256: str,
        repairs: list[dict[str, Any]] | None = None,
        note: str | None = None,
        turn_completed_event: dict[str, Any] | None = None,
        guard: Callable[[list[dict[str, Any]]], None] | None = None,
    ) -> dict[str, Any]:
        """Apply a Change Set and all completion evidence atomically.

        ``turn_completed_event`` is the terminal ``assistant_turn_completed``
        appended in the same transaction as the Change Set, so a cancel that
        races finalization yields either a cancelled turn with no Change Set or
        a completed turn with its Change Set, never an orphan. ``guard`` runs
        under the session row lock before any write; raising from it (a cancel
        marker already committed) rolls the whole batch back.
        """
        invocation_id = str(invocation_row.get("invocation_id") or "")
        with self._tenant_session_factory() as db:
            locked_session, invocation = self._lock_candidate_workspace_tool_invocation(db, invocation_id)
            if (
                invocation.tool_name
                not in {"edit", "patch", "prepare_changeset", "write"}
                or not self._candidate_workspace_invocation_identity_matches(
                    invocation,
                    invocation_row,
                )
            ):
                raise CandidateWorkspaceToolEffectError(
                    "assistant_turn_state_malformed"
                )
            tenant_id = invocation.tenant_id
            session_id = invocation.session_id
            existing_changeset = db.execute(
                select(CandidateWorkspaceChangeSetModel)
                .where(CandidateWorkspaceChangeSetModel.changeset_id == changeset_id)
                .with_for_update()
            ).scalar_one_or_none()
            if invocation.status == "completed":
                if existing_changeset is None:
                    raise CandidateWorkspaceToolEffectError(
                        "assistant_turn_state_malformed"
                    )
                result = {
                    "changeset_id": changeset_id,
                    "status": "applied",
                    "summary": summary,
                    "operation_count": len(operations),
                    "supersedes_changeset_id": (
                        existing_changeset.supersedes_changeset_id
                    ),
                    "instruction_length": instruction_length,
                    "compiled_sha256": compiled_sha256,
                    **({"repairs": repairs} if repairs else {}),
                }
                if (
                    invocation.result != result
                    or invocation.result_sha256
                    != tool_result_sha256(result)
                    or existing_changeset.tenant_id != tenant_id
                    or existing_changeset.session_id != session_id
                    or existing_changeset.summary != summary
                    or existing_changeset.rationale != rationale
                    or existing_changeset.operations != operations
                    or existing_changeset.created_by_actor != "assistant"
                    or existing_changeset.note != note
                ):
                    raise CandidateWorkspaceToolEffectError(
                        "assistant_turn_state_malformed"
                    )
                return self.candidate_workspace_tool_invocations._serialize_row(
                    invocation
                )
            if invocation.status != "requested" or existing_changeset is not None:
                raise CandidateWorkspaceToolEffectError(
                    "assistant_turn_state_malformed"
                )
            if locked_session.status not in {"active", "ready", "in_progress"}:
                raise CandidateWorkspaceToolEffectError("candidate_workspace_mutation_closed")
            from app.repositories.session_clock import session_time_expired

            locked_events = [
                SQLEventMap._serialize(event)
                for event in db.execute(
                    select(EventLogModel)
                    .where(EventLogModel.session_id == session_id)
                    .order_by(EventLogModel.stream_position.asc())
                ).scalars()
            ]
            if session_time_expired(locked_session, events=locked_events):
                raise CandidateWorkspaceToolEffectError("candidate_session_time_expired")
            if guard is not None:
                guard(locked_events)

            supersedes_changeset_id = None
            now = _now()
            changeset = CandidateWorkspaceChangeSetModel(
                changeset_id=changeset_id,
                tenant_id=tenant_id,
                session_id=session_id,
                status="applied",
                summary=summary,
                rationale=rationale,
                operations=deepcopy(operations),
                note=note,
                created_by_actor="assistant",
                supersedes_changeset_id=supersedes_changeset_id,
                apply_error_code=None,
                created_at=now,
                decided_at=None,
                applied_at=now,
            )
            db.add(changeset)
            try:
                self._apply_candidate_workspace_operations(db, changeset, invocation.request_message_id)
            except (CandidateWorkspaceApplyError, FormatError) as exc:
                raise CandidateWorkspaceToolEffectError(str(exc)) from exc
            revisions = [
                {"artifact_id": row.artifact_id, "revision_id": row.revision_id}
                for row in db.new
                if isinstance(row, CandidateWorkspaceArtifactRevisionModel)
                and row.created_from_changeset_id == changeset_id
            ]
            result = {
                "changeset_id": changeset_id,
                "status": "applied",
                "summary": summary,
                "operation_count": len(operations),
                "supersedes_changeset_id": supersedes_changeset_id,
                "instruction_length": instruction_length,
                "compiled_sha256": compiled_sha256,
                **({"repairs": repairs} if repairs else {}),
            }
            result_hash = tool_result_sha256(result)
            invocation.status = "completed"
            invocation.result = deepcopy(result)
            invocation.result_sha256 = result_hash
            invocation.error_code = None
            invocation.updated_at = now
            invocation.completed_at = now

            common_payload = {
                "actor_type": "assistant",
                "assistant_turn_id": invocation.assistant_turn_id,
                "request_message_id": invocation.request_message_id,
                "assistant_tool_invocation_id": invocation.invocation_id,
                "provider_tool_call_id": invocation.provider_tool_call_id,
                "step_index": invocation.step_index,
                "tool_name": invocation.tool_name,
            }
            events: list[StreamEvent] = []
            events.extend(
                build_stream_events(
                    [
                        {
                            "event_type": "assistant_changeset_prepare_requested",
                            "payload": {
                                **common_payload,
                                "instruction_length": instruction_length,
                            },
                            "producer_event_id": (
                                f"assistant-turn-prepare-requested:{invocation.assistant_turn_id}"
                            ),
                        }
                    ],
                    producer="assistant_changeset",
                )
            )
            events.extend(
                build_stream_events(
                    [
                        {
                            "event_type": "changeset_created",
                            "payload": {
                                "changeset_id": changeset_id,
                                "summary": summary,
                                "status": "applied",
                                "operation_count": len(operations),
                                "supersedes_changeset_id": supersedes_changeset_id,
                            },
                            "producer_event_id": (
                                f"assistant-turn-changeset-created:{invocation.assistant_turn_id}"
                            ),
                        }
                    ],
                    producer="candidate_workspace",
                )
            )
            events.extend(
                build_stream_events(
                    [
                        {
                            "event_type": "assistant_changeset_prepared",
                            "payload": {
                                **common_payload,
                                "changeset_id": changeset_id,
                                "operation_count": len(operations),
                            },
                            "producer_event_id": (
                                f"assistant-turn-changeset-prepared:{invocation.assistant_turn_id}"
                            ),
                        }
                    ],
                    producer="assistant_tools",
                )
            )
            events.extend(
                build_stream_events(
                    [
                        {
                            "event_type": "assistant_changeset_prepare_completed",
                            "payload": {
                                **common_payload,
                                "changeset_id": changeset_id,
                                "operation_count": len(operations),
                            },
                            "producer_event_id": (
                                f"assistant-turn-prepare-completed:{invocation.assistant_turn_id}"
                            ),
                        },
                        {
                            "event_type": "assistant_workspace_tool_completed",
                            "payload": {
                                **common_payload,
                                "result_bytes": len(
                                    json.dumps(
                                        result,
                                        ensure_ascii=False,
                                        sort_keys=True,
                                        default=str,
                                    ).encode("utf-8")
                                ),
                                "result_sha256": result_hash,
                            },
                            "producer_event_id": (
                                f"assistant-turn-tool-completed:{invocation.assistant_turn_id}:{invocation.step_index}"
                            ),
                        },
                    ],
                    producer="assistant_changeset",
                )
            )
            events.extend(
                build_stream_events(
                    [{
                        "event_type": "changeset_applied",
                        "payload": {
                            "changeset_id": changeset_id,
                            "revisions": revisions,
                            "summary": summary,
                            "status": "applied",
                            "operation_count": len(operations),
                            "supersedes_changeset_id": supersedes_changeset_id,
                            **({"changeset_anchor_relocated": True} if any(
                                operation.get("anchor_relocated") is True
                                for operation in operations
                            ) else {}),
                        },
                        "producer_event_id": f"assistant-turn-changeset-applied:{invocation.assistant_turn_id}",
                    }],
                    producer="candidate_workspace_system",
                )
            )
            if turn_completed_event is not None:
                events.extend(
                    build_stream_events(
                        [turn_completed_event],
                        producer="assistant",
                    )
                )
            self._append_candidate_workspace_tool_events(
                db,
                tenant_id=tenant_id,
                session_id=session_id,
                events=events,
            )
            db.commit()
            return self.candidate_workspace_tool_invocations._serialize_row(invocation)
