"""Replay one candidate request through the arm's complete assistant turn."""

from contextlib import contextmanager, ExitStack
from datetime import datetime, timedelta
from importlib import import_module
from importlib.util import find_spec
import json
from time import monotonic
from threading import Lock
from unittest.mock import patch
from uuid import UUID

from scripts.prompt_lab.adapters.base import Output
from scripts.prompt_lab.adapters.assistant_models import models_by_name
from scripts.prompt_lab.adapters.assistant_state import freeze_state, remap
from scripts.prompt_lab.adapters.assistant_restore import restore_state
from scripts.prompt_lab.errors import LabError, safe_error_code
from scripts.prompt_lab.providers import parity


# The production provider seam is process-global, so assistant cases cannot overlap.
TURN_LOCK = Lock()


@contextmanager
def turn_clock(boundary):
    started = monotonic()
    anchor = datetime.fromisoformat(boundary)

    def now():
        return anchor + timedelta(seconds=monotonic() - started)

    with ExitStack() as stack:
        for target in (
            "app.services.session_timebox._now",
            "app.repositories.session_clock._now",
            "app.services.candidate_workspace._now_utc",
            "app.services.candidate_workspace_assistant_turn._now_utc",
            "app.services.candidate_workspace_turn.lifecycle._now_utc",
            "app.repositories.sql_store._now",
            "app.repositories.sql_store_domains.audit._now",
            "app.repositories.sql_store_domains.events._now",
            "app.repositories.sql_store_domains.idempotency._now",
            "app.repositories.sql_store_domains.maps._now",
            "app.repositories.sql_store_domains.workspace_changesets._now",
            "app.repositories.sql_store_domains.workspace_context._now",
            "app.repositories.sql_store_domains.workspace_operations._now",
            "app.repositories.sql_store_domains.workspace_revisions._now",
            "app.repositories.sql_store_domains.workspace_shell._now",
            "app.repositories.sql_store_domains.workspace_tools._now",
        ):
            module_name, attribute = target.rsplit(".", 1)
            # find_spec imports parents, so check the optional split package first.
            if find_spec(module_name.rpartition(".")[0]) is None or find_spec(module_name) is None:
                continue
            module = import_module(module_name)
            if hasattr(module, attribute):
                stack.enter_context(patch.object(module, attribute, now))
        yield


def read_output(state, ids, turn_failure=None):
    from sqlalchemy import select
    from app.db.session import SessionLocal

    models = models_by_name()
    CandidateWorkspaceArtifactModel = models["CandidateWorkspaceArtifactModel"]
    CandidateWorkspaceArtifactRevisionModel = models["CandidateWorkspaceArtifactRevisionModel"]
    CandidateWorkspaceChangeSetModel = models["CandidateWorkspaceChangeSetModel"]
    CandidateWorkspaceMessageModel = models["CandidateWorkspaceMessageModel"]
    CandidateWorkspaceToolInvocationModel = models["CandidateWorkspaceToolInvocationModel"]
    EventLogModel = models["EventLogModel"]
    session_id = state["session"]["id"]
    request_id = state["message"]["message_id"]
    reverse = {value: key for key, value in ids.items()}
    before = {row["artifact_id"]: row["latest_revision_id"] for row in state["artifacts"]}
    with SessionLocal() as db:
        events = list(
            db.scalars(
                select(EventLogModel)
                .where(EventLogModel.session_id == session_id)
                .order_by(EventLogModel.stream_position)
            )
        )
        terminals = [
            row
            for row in events
            if row.event_type in {"assistant_turn_completed", "assistant_turn_cancelled", "assistant_turn_failed"}
            and row.payload.get("request_message_id") == request_id
        ]
        if len(terminals) > 1 or not terminals and not turn_failure:
            raise LabError("assistant_terminal_unavailable")
        terminal = terminals[0] if terminals else None
        payload = terminal.payload if terminal else {}
        messages = list(
            db.scalars(
                select(CandidateWorkspaceMessageModel)
                .where(
                    CandidateWorkspaceMessageModel.session_id == session_id,
                    CandidateWorkspaceMessageModel.role == "assistant",
                )
                .order_by(CandidateWorkspaceMessageModel.seq)
            )
        )
        replies = [row for row in messages if row.metadata_json.get("request_message_id") == request_id]
        failure = payload.get("error_code") or turn_failure
        kind = payload.get("outcome_kind")
        outcome = (
            "cancel"
            if terminal and terminal.event_type == "assistant_turn_cancelled"
            else "change_set"
            if kind == "change_set"
            else "message"
        )
        reply = replies[-1].body if replies else ""
        if replies and replies[-1].metadata_json.get("interaction_type") == "question":
            outcome = "question"
        if outcome == "change_set":
            changeset = db.get(CandidateWorkspaceChangeSetModel, payload["changeset_id"])
            reply = changeset.note or ""
        tools = list(
            db.scalars(
                select(CandidateWorkspaceToolInvocationModel)
                .where(
                    CandidateWorkspaceToolInvocationModel.session_id == session_id,
                    CandidateWorkspaceToolInvocationModel.request_message_id == request_id,
                )
                .order_by(CandidateWorkspaceToolInvocationModel.step_index)
            )
        )
        files = []
        generated_ids = {row.invocation_id for row in tools} | {row.message_id for row in replies}
        generated_ids.update(payload[key] for key in ("assistant_turn_id", "changeset_id") if key in payload)
        for artifact in db.scalars(
            select(CandidateWorkspaceArtifactModel).where(CandidateWorkspaceArtifactModel.session_id == session_id)
        ):
            if before.get(artifact.artifact_id) == artifact.latest_revision_id:
                continue
            revision = db.get(CandidateWorkspaceArtifactRevisionModel, artifact.latest_revision_id)
            generated_ids.add(revision.revision_id)
            file = dict(title=artifact.title, content=revision.content)
            if artifact.artifact_id in reverse:
                file["id"] = reverse[artifact.artifact_id]
            else:
                generated_ids.add(artifact.artifact_id)
                file["path"] = revision.metadata_json["path"]
            files.append(file)

        def stable(value, field="", *, todo=False):
            if isinstance(value, dict):
                return {
                    ("todo_status" if key == "status" and todo else key): stable(item, key, todo=todo)
                    for key, item in value.items()
                    if not ((key == "id" or key.endswith("_id")) and isinstance(item, str) and item in generated_ids)
                }
            if isinstance(value, list):
                return [stable(item, field, todo=todo) for item in value]
            if isinstance(value, str):
                for restored, exported in reverse.items():
                    value = value.replace(restored, exported)
            return remap(value, reverse, field)

        output = dict(
            tool_steps=[
                dict(
                    name=row.tool_name, status=row.status, arguments=stable(row.arguments, todo=row.tool_name == "todo")
                )
                for row in tools
            ],
            files_changed=sorted((stable(file) for file in files), key=lambda row: row.get("id", row.get("path", ""))),
            reply_text=stable(reply),
            failure_code=failure,
        )
        if not failure:
            output["outcome"] = outcome
        return output


class AssistantAdapter:
    agent = "assistant"

    def freeze(self, case, ctx):
        return freeze_state(case, ctx)

    def run(self, case, frozen, ctx):
        from scripts.prompt_lab.worker import ASSISTANT_DATABASE

        with TURN_LOCK, turn_clock(frozen["boundary_at"]):
            token = ASSISTANT_DATABASE.set(True)
            try:
                return self._run(case, frozen, ctx)
            finally:
                ASSISTANT_DATABASE.reset(token)

    def _run(self, case, frozen, ctx):
        from app.core.principal_context import with_principal
        from app.core.security import UserContext
        from app.services.candidate_workspace_assistant_turn import (
            CandidateWorkspaceAssistantTurnError,
            run_candidate_workspace_assistant_turn,
        )

        state, ids, principal = restore_state(case, frozen, ctx)
        factory = ctx.provider_factory
        calls = frozen["llm_calls"]
        factory.recorded = (
            calls
            if (ctx.dry_run or factory.capture_recorded) and all(row.get("raw_response_body") for row in calls)
            else []
        )
        factory.replay_ids = ids
        requests = []

        def provider(**kwargs):
            recorded = factory("assistant", **kwargs)
            if ctx.dry_run:
                # Tool definitions depend on the arm's selected model, including offline runs.
                recorded.provider.model = ctx.runtime["agents"]["assistant"]["model"]
                from app.providers.litellm_provider import _workspace_messages

                original = recorded.workspace_turn

                def capture(prompt, **options):
                    requests.append(
                        (
                            factory.replay_complete,
                            [tool.name for tool in options.get("tools", ())],
                            _workspace_messages(
                                prompt,
                                options.get("tool_history", ()),
                                options.get("continuation_from"),
                                options.get("system_message"),
                            ),
                        )
                    )
                    return original(prompt, **options)

                recorded.workspace_turn = capture
            return recorded

        with (
            with_principal(principal),
            patch("app.services.assistant.get_assistant_provider", side_effect=provider),
        ):
            failure = None
            try:
                run_candidate_workspace_assistant_turn(
                    session_id=UUID(state["session"]["id"]),
                    user=UserContext(
                        role="candidate",
                        user_id=principal.user_id,
                        organization_id=principal.tenant_id,
                        org_slug=principal.tenant_id,
                    ),
                    request_message_id=state["message"]["message_id"],
                )
            except CandidateWorkspaceAssistantTurnError as error:
                # The durable terminal owns the failure code, including tool failures.
                failure = safe_error_code(error)
            output = read_output(state, ids, failure)
        factory.drain()
        if ctx.dry_run and ctx.arm == "production":
            recorded = frozen["llm_calls"]
            for index, (call, prompt) in enumerate(zip(factory.calls, factory.prompts, strict=True)):
                text = prompt["text"]
                complete, tool_names, request = requests[index]
                messages = json.dumps(request, ensure_ascii=False)
                for old, new in ids.items():
                    messages = messages.replace(new, old)
                stored = recorded[index] if index < len(recorded) else None
                factory.capture_stored_prompt(call, text, stored)
                call["prompt_parity"] = parity(text, stored) if complete else "not_recorded"
                if call["prompt_parity"] in {"equal", "reordered"}:
                    from scripts.rescore_export import stored_prompt

                    messages = json.loads(messages)
                    # The prompt already passed parity; compare the remaining message fields exactly.
                    next(message for message in messages if message["role"] == "user")["content"] = stored_prompt(
                        stored
                    )
                    tools = stored.get("request_params", {}).get("tools")
                    if messages != stored["prompt_messages"]:
                        call["prompt_parity"] = "differs"
                    elif tools is None:
                        call["prompt_parity"] = "not_recorded"
                    elif tool_names != [tool["function"]["name"] for tool in tools]:
                        call["prompt_parity"] = "differs"
        display = [
            {"title": "Message", "text": frozen["message"]["body"]},
            {"title": "Reply", "text": output["reply_text"]},
        ]
        display.extend(
            {
                "title": f"Changed: {row['title']}",
                "text": row["content"]
                if isinstance(row["content"], str)
                else json.dumps(row["content"], ensure_ascii=False),
            }
            for row in output["files_changed"]
        )
        return Output(
            output=output,
            display=display,
            status="failed" if output["failure_code"] else "ok",
            failure_code=output["failure_code"],
        )


ADAPTER = AssistantAdapter()
