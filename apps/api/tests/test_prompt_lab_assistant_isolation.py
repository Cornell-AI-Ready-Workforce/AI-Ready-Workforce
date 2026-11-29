import multiprocessing
import os
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select

from test_prompt_lab_assistant import assistant_export as assistant_export, context, lab_databases
from scripts.prompt_lab.adapters.assistant import ADAPTER, read_output
from scripts.prompt_lab.cases import Case


def _turn_probe(connection, frozen, source_case, run, mode):
    from scripts.prompt_lab.adapters.assistant_state import ScratchDatabase

    scratch = ScratchDatabase(run, "production")
    os.environ["AIW_DATABASE_URL"] = scratch.url
    os.environ["AIW_DATABASE_OWNER_URL"] = scratch.owner_url
    os.environ["AIW_SESSION_ARTIFACTS_DIR"] = str(scratch.artifacts_dir)
    os.environ["LITELLM_MODE"] = "PRODUCTION"
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    try:
        scratch.create()
        tree = Path(__file__).resolve().parents[3]
        scratch.migrate(tree)
        from unittest.mock import patch
        from app.db.session import SessionLocal
        from app.models.sessions import SessionModel
        from app.models.workspace import CandidateWorkspaceArtifactModel, CandidateWorkspaceMessageModel
        from app.providers.contracts import AssistantTurnTextProviderOutput, AssistantTurnToolCallProviderOutput
        from app.providers.smoke_provider import SmokeProvider

        seen_sessions = []

        def turn(provider, prompt, **kwargs):
            with SessionLocal() as db:
                sessions = list(db.scalars(select(SessionModel)))
                assert len(sessions) == 1  # Unfiltered SELECT must still be tenant-isolated.
                seen_sessions.append(sessions[0].id)
                artifacts = list(db.scalars(select(CandidateWorkspaceArtifactModel)))
                assert len(artifacts) == len(frozen["artifacts"])
                from app.models.workspace import CandidateWorkspaceChangeSetModel, CandidateWorkspaceStagedOutputModel

                prior = db.scalars(select(CandidateWorkspaceChangeSetModel)).one()
                staged = db.scalars(select(CandidateWorkspaceStagedOutputModel)).one()
                assert prior.operations[0]["staged_output_id"] == staged.staged_output_id
                assert staged.content == "Before"
                artifact_id = next(row.artifact_id for row in artifacts if row.title == "note.md")
                assert [
                    row.body
                    for row in db.scalars(
                        select(CandidateWorkspaceMessageModel).order_by(CandidateWorkspaceMessageModel.seq)
                    )
                ] == ["Earlier request", "Earlier reply", "What changed?"]
            assert "Earlier reply" in prompt and "Later reply" not in prompt
            assert {"shell", "todo"}.isdisjoint(tool.name for tool in kwargs["tools"])
            if mode == "error":
                raise RuntimeError("synthetic provider error")
            if not kwargs["tool_history"]:
                return AssistantTurnToolCallProviderOutput(
                    kind="tool_call",
                    tool_name="read",
                    arguments={"artifact_id": artifact_id},
                    tool_call_id="read",
                    model=provider.model,
                    provider="smoke",
                    latency_ms=0,
                )
            assert kwargs["tool_history"][0].output["content"] == "Before"
            if mode == "question":
                return AssistantTurnToolCallProviderOutput(
                    kind="tool_call",
                    tool_name="question",
                    arguments={
                        "prompt": "Synthetic question",
                        "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
                        "allow_free_text": True,
                    },
                    tool_call_id="question",
                    model=provider.model,
                    provider="smoke",
                    latency_ms=0,
                )
            if mode == "change_set":
                return AssistantTurnToolCallProviderOutput(
                    kind="tool_call",
                    tool_name="write",
                    arguments={
                        "summary": "Synthetic update",
                        "rationale": "Synthetic test",
                        "files": [
                            {
                                "path": "outputs/note.md",
                                "base_revision_id": kwargs["tool_history"][0].output["revision_id"],
                                "content": "After",
                            }
                        ],
                        "supersede_pending": False,
                    },
                    tool_call_id="write",
                    model=provider.model,
                    provider="smoke",
                    latency_ms=0,
                )
            return AssistantTurnTextProviderOutput(
                kind="assistant_message",
                content="Synthetic reply",
                model=provider.model,
                provider="smoke",
                latency_ms=0,
            )

        results = []
        with patch.object(SmokeProvider, "workspace_turn", turn):
            for _ in range(2):
                ctx = context(Path(run))
                ctx.scratch_database_url = scratch.url
                result = ADAPTER.run(Case.model_validate(source_case), frozen, ctx)
                results.append(
                    dict(
                        output=result.output,
                        status=result.status,
                        display=result.display,
                        calls=ctx.provider_factory.calls,
                    )
                )
        connection.send(dict(results=results, sessions=seen_sessions))
    except BaseException:
        import traceback

        connection.send(dict(error=traceback.format_exc()))
    finally:
        scratch.drop()
        connection.close()


@pytest.mark.parametrize(
    "mode,assistant_export",
    [(mode, mode) for mode in ("message", "change_set", "question", "question_answer", "error")],
    indirect=["assistant_export"],
)
def test_full_turn_and_repeat_isolation(assistant_export, tmp_path, mode):
    case, _, artifact, _ = assistant_export
    frozen = ADAPTER.freeze(case, context(tmp_path))
    for row in frozen["llm_calls"][-1:] if mode == "message" else frozen["llm_calls"]:
        row.pop("raw_response_body")
    if mode == "change_set":
        from datetime import datetime, timedelta

        def historical(value, key=""):
            if isinstance(value, dict):
                return {key: historical(item, key) for key, item in value.items()}
            if isinstance(value, list):
                return [historical(item) for item in value]
            if isinstance(value, str) and key.endswith("_at"):
                return (datetime.fromisoformat(value) - timedelta(days=365)).isoformat()
            return value

        frozen = historical(frozen)
        frozen["session"]["policy"]["time_limit_minutes"] = 20
        from app.repositories.session_clock import session_time_expired

        assert session_time_expired(frozen["session"], events=frozen["events"])
    mp = multiprocessing.get_context("spawn")
    parent, child = mp.Pipe()
    run = tmp_path / f"run-{uuid4().hex}"
    process = mp.Process(target=_turn_probe, args=(child, frozen, case.model_dump(), str(run), mode))
    process.start()
    child.close()
    try:
        assert parent.poll(45), "turn probe sent no result within 45 s"
        result = parent.recv()
        assert "error" not in result, result.get("error")
        assert len(set(result["sessions"])) == 2
        first, second = result["results"]
        assert first["output"] == second["output"]
        if mode == "error":
            assert first["status"] == "failed"
            assert first["output"]["failure_code"] == "assistant_turn_provider_unavailable"
            assert "outcome" not in first["output"]
        else:
            assert first["status"] == "ok", first["output"]
            assert first["output"]["outcome"] == ("message" if mode == "question_answer" else mode)
            assert len(first["calls"]) == 2
            assert all(call["prompt_parity"] == "not_recorded" for call in first["calls"][1:])
            assert first["output"]["tool_steps"][0] == dict(
                name="read", status="completed", arguments={"artifact_id": artifact["artifact_id"]}
            )
            if mode in {"message", "question_answer"}:
                assert first["output"]["reply_text"] == "Synthetic reply"
                assert first["output"]["files_changed"] == []
            elif mode == "change_set":
                assert first["output"]["files_changed"] == [
                    dict(id=artifact["artifact_id"], title="note.md", content="After")
                ]
                assert first["display"][-1] == dict(title="Changed: note.md", text="After")
    finally:
        # The probe drops its scratch database after it sends the result; wait for the drop to finish.
        process.join(60)
        hung = process.is_alive()
        if hung:
            process.terminate()
            process.join()
        parent.close()
    assert not hung, "turn probe did not exit within 60 s of its result; scratch database drop did not finish"
    assert process.exitcode == 0, f"turn probe exited with code {process.exitcode}"
    from scripts.prompt_lab.adapters.assistant_state import ScratchDatabase

    assert ScratchDatabase(run, "production").name not in lab_databases()


def test_read_output_keeps_historical_todo_step(client, candidate_headers):
    from app.services.candidate_workspace_tool_invocations import complete_tool_invocation
    from test_turn_progress_view import _append, _start_turn, _tool

    session_id, request_id, turn_id = _start_turn(client, candidate_headers)
    plan = {"items": [{"id": "plan", "label": "Inspect", "status": "pending"}]}
    invocation_id = _tool(session_id, request_id, turn_id, 0, tool_name="todo", arguments=plan)
    complete_tool_invocation(invocation_id, result=plan)
    _append(session_id, "assistant_turn_completed", turn_id, request_id)

    output = read_output({"session": {"id": session_id}, "message": {"message_id": request_id}, "artifacts": []}, {})

    assert output["tool_steps"] == [{
        "name": "todo", "status": "completed",
        "arguments": {"items": [{"id": "plan", "label": "Inspect", "todo_status": "pending"}]},
    }]
