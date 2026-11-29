from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

from sqlalchemy import select

from app.events.registry import build_stream_events
from app.models.workspace import (
    CandidateWorkspaceStagedOutputModel,
)
from app.content.candidate_workspace_identity import (
    tool_result_sha256,
)
from app.repositories.sql_store_domains.values import _now
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceToolEffectError


class SQLWorkspaceShellMixin:
    def complete_candidate_workspace_shell_tool_invocation(
        self,
        *,
        invocation_row: dict[str, Any],
        staged_outputs: list[dict[str, Any]],
        result: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist shell outputs, receipt completion, and evidence as one effect."""
        invocation_id = str(invocation_row.get("invocation_id") or "")
        result_hash = tool_result_sha256(result)
        with self._tenant_session_factory() as db:
            _, invocation = self._lock_candidate_workspace_tool_invocation(db, invocation_id)
            if (
                invocation.tool_name != "shell"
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
            if invocation.status == "completed":
                if (
                    invocation.result != result
                    or invocation.result_sha256 != result_hash
                ):
                    raise CandidateWorkspaceToolEffectError(
                        "assistant_turn_state_malformed"
                    )
                for expected in staged_outputs:
                    staged = db.execute(
                        select(CandidateWorkspaceStagedOutputModel).where(
                            CandidateWorkspaceStagedOutputModel.staged_output_id
                            == expected["staged_output_id"]
                        )
                    ).scalar_one_or_none()
                    if staged is None or any(
                        actual != expected_value
                        for actual, expected_value in (
                            (staged.tenant_id, tenant_id),
                            (staged.session_id, session_id),
                            (staged.output_type, expected["output_type"]),
                            (staged.content, expected["content"]),
                            (staged.metadata_json, expected["metadata"]),
                            (staged.created_by_actor, expected["created_by_actor"]),
                        )
                    ):
                        raise CandidateWorkspaceToolEffectError(
                            "assistant_turn_state_malformed"
                        )
                return self.candidate_workspace_tool_invocations._serialize_row(
                    invocation
                )
            if invocation.status != "requested":
                raise CandidateWorkspaceToolEffectError(
                    "assistant_turn_state_malformed"
                )

            now = _now()
            for expected in staged_outputs:
                if (
                    expected.get("tenant_id") != tenant_id
                    or expected.get("session_id") != session_id
                ):
                    raise CandidateWorkspaceToolEffectError(
                        "assistant_turn_state_malformed"
                    )
                existing = db.execute(
                    select(CandidateWorkspaceStagedOutputModel).where(
                        CandidateWorkspaceStagedOutputModel.staged_output_id
                        == expected["staged_output_id"]
                    )
                ).scalar_one_or_none()
                if existing is not None:
                    raise CandidateWorkspaceToolEffectError(
                        "assistant_turn_state_malformed"
                    )
                db.add(
                    CandidateWorkspaceStagedOutputModel(
                        staged_output_id=expected["staged_output_id"],
                        tenant_id=tenant_id,
                        session_id=session_id,
                        output_type=expected["output_type"],
                        content=deepcopy(expected["content"]),
                        metadata_json=deepcopy(expected["metadata"]),
                        status="staged",
                        created_by_actor=expected["created_by_actor"],
                        created_at=now,
                    )
                )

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
            raw_events: list[dict[str, Any]] = []
            for index, staged in enumerate(staged_outputs):
                raw_events.append(
                    {
                        "event_type": "assistant_output_staged",
                        "payload": {
                            "actor_type": "assistant",
                            "staged_output_id": staged["staged_output_id"],
                            "output_type": staged["output_type"],
                        },
                        "producer_event_id": (
                            "assistant-turn-shell-output-staged:"
                            f"{invocation.assistant_turn_id}:{invocation.step_index}:{index}"
                        ),
                    }
                )
            raw_events.append(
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
                }
            )
            self._append_candidate_workspace_tool_events(
                db,
                tenant_id=tenant_id,
                session_id=session_id,
                events=build_stream_events(raw_events, producer="assistant"),
            )
            db.commit()
            return self.candidate_workspace_tool_invocations._serialize_row(invocation)
