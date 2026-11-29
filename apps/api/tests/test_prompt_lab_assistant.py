from prompt_lab_fixtures import PARTICIPANT_ID, task_definitions
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import shutil
import signal
import subprocess
from unittest.mock import patch
from uuid import uuid4
from threading import BoundedSemaphore

import pytest
from sqlalchemy import select
import yaml

from scripts.prompt_lab.adapters.assistant import ADAPTER
from scripts.prompt_lab.adapters.base import ArmContext
from scripts.prompt_lab.cases import Case
from scripts.prompt_lab.errors import LabError
from scripts.prompt_lab.providers import ProviderFactory
from prompt_lab_fixtures import fixture_runtime, reorder_json_lines, write_runtime


@pytest.fixture
def assistant_export(tmp_path, client, request, monkeypatch):
    from test_assistant_persona_v3 import _v3_session
    from app.db.session import SessionLocal
    from app.services.candidate_workspace import workspace_service as workspace
    from app.services.export_serialization import serialized_row
    from app.services.research_exports import RAW_RECORD_CLASSES
    from app.repositories.runtime import session_repository
    from app.core.config import get_settings

    monkeypatch.setenv("AIW_SESSION_EXECUTOR_BACKEND", "disabled")
    get_settings.cache_clear()

    session = _v3_session()
    session.candidate_id = f"assessment_{PARTICIPANT_ID.replace('-', '')}"
    session.policy.update(assessment_participant_id=PARTICIPANT_ID, attempt_index=1)
    session_repository.save_session(session)
    session_repository.append_events(
        session.id,
        [{"event_type": "session_started", "payload": {"source": "preflight_accepted"}}],
        producer="session_lifecycle",
    )
    session_repository.append_events(
        session.id,
        [
            {"event_type": "candidate_preflight_acknowledged", "payload": {"raw_content_opt_in": True}},
        ],
        producer="session_ingest",
    )
    artifact = workspace.create_artifact(
        session_id=str(session.id),
        artifact_type="md",
        title="note.md",
        content="Before",
        metadata={"path": "outputs/note.md"},
        created_by_actor="system",
    )
    earlier_request = workspace.append_message(
        session_id=str(session.id), role="candidate", body="Earlier request", created_by_actor="candidate", metadata={}
    )
    question = workspace.append_message(
        session_id=str(session.id),
        role="assistant",
        body="Earlier reply",
        created_by_actor="assistant",
        metadata={
            "interaction_type": "question",
            "question": {
                "prompt": "Earlier reply",
                "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
                "allow_free_text": True,
            },
        },
    )
    staged = workspace.create_staged_output(
        session_id=str(session.id), output_type="md", content="Before", created_by_actor="assistant"
    )
    from workspace_helpers import seed_legacy_workspace_changeset

    session_repository.append_events(
        session.id,
        [
            {
                "event_type": "assistant_changeset_prepare_requested",
                "payload": {"request_message_id": earlier_request["message_id"]},
            }
        ],
        producer="assistant_changeset",
    )
    prior_changeset = seed_legacy_workspace_changeset(
        session_id=str(session.id),
        summary="Earlier update",
        rationale="Synthetic",
        status="applied",
        operations=[{"op": "create_artifact_from_staged_output", "staged_output_id": staged["staged_output_id"]}],
    )
    session_repository.append_events(
        session.id,
        [
            {
                "event_type": "assistant_changeset_prepare_completed",
                "payload": {
                    "request_message_id": earlier_request["message_id"],
                    "changeset_id": prior_changeset["changeset_id"],
                },
            }
        ],
        producer="assistant_changeset",
    )
    from workspace_helpers import seed_requested_tool_invocation
    from app.services.ai_assistant_tools import _artifact_read_result
    from app.content.candidate_workspace_identity import tool_result_sha256
    from app.repositories.store import store

    invocation = seed_requested_tool_invocation(
        invocation_id=str(uuid4()),
        tenant_id=session.tenant_id,
        session_id=str(session.id),
        assistant_turn_id=str(uuid4()),
        request_message_id=earlier_request["message_id"],
        step_index=0,
        provider_tool_call_id="prior-read",
        tool_name="read",
        arguments={"artifact_id": artifact["artifact_id"]},
    )
    # This historical carried read predates the fixture's recorded turn history.
    result = _artifact_read_result(artifact)
    store.candidate_workspace_tool_invocations[invocation["invocation_id"]] = {
        **invocation, "status": "completed", "result": result,
        "result_sha256": tool_result_sha256(result), "completed_at": invocation["created_at"],
    }
    context_item = workspace.create_context_item(
        tenant_id=session.tenant_id,
        session_id=str(session.id),
        candidate_id=session.candidate_id,
        context_item_id=str(uuid4()),
        source_kind="artifact_revision",
        source_id=artifact["artifact_id"],
        source_revision_id=artifact["latest_revision_id"],
        source_content_hash=artifact["latest_revision"]["content_hash"],
        segments=[
            dict(text_node_id="content", start_utf16=0, end_utf16=6, quote_sha256=hashlib.sha256(b"Before").hexdigest())
        ],
    )
    message = workspace.append_message(
        session_id=str(session.id),
        role="candidate",
        body="What changed?",
        created_by_actor="candidate",
        created_by_subject=session.candidate_id,
        metadata={
            "interaction_type": "question_answer",
            "question_message_id": question["message_id"],
            "selected_option_id": None,
            "free_text": "What changed?",
        }
        if getattr(request, "param", None) == "question_answer"
        else {"context_item_ids": [context_item["context_item_id"]]},
    )
    from app.core.security import UserContext
    from app.services.candidate_workspace_assistant_turn import run_candidate_workspace_assistant_turn

    captured = context(tmp_path).provider_factory
    requests = []
    tools = []
    responses = []

    def provider(**kwargs):
        from app.providers.litellm_provider import _workspace_messages

        recorder = captured("assistant", **kwargs)
        recorder.provider.model = captured.runtime["agents"]["assistant"]["model"]
        smoke = recorder.provider.workspace_turn

        def read_then_reply(prompt, **options):
            from app.providers.contracts import AssistantTurnToolCallProviderOutput

            if not options["tool_history"]:
                return AssistantTurnToolCallProviderOutput(
                    kind="tool_call",
                    tool_name="read",
                    arguments={"artifact_id": artifact["artifact_id"]},
                    tool_call_id="recorded-read",
                    model=recorder.provider.model,
                    provider="smoke",
                    latency_ms=0,
                )
            if getattr(request, "param", None) == "revision":
                return AssistantTurnToolCallProviderOutput(
                    kind="tool_call",
                    tool_name="write",
                    arguments={
                        "summary": "Synthetic update",
                        "rationale": "Synthetic test",
                        "files": [
                            {
                                "path": "outputs/note.md",
                                "base_revision_id": artifact["latest_revision_id"],
                                "content": "After",
                            }
                        ],
                        "supersede_pending": False,
                    },
                    tool_call_id="recorded-write",
                    model=recorder.provider.model,
                    provider="smoke",
                    latency_ms=0,
                )
            return smoke(prompt, **options)

        recorder.provider.workspace_turn = read_then_reply
        original = recorder.workspace_turn

        def capture(prompt, **options):
            tools.append([dict(function=dict(name=tool.name)) for tool in options["tools"]])
            requests.append(
                _workspace_messages(
                    prompt,
                    options.get("tool_history", ()),
                    options.get("continuation_from"),
                    options.get("system_message"),
                )
            )
            output = original(prompt, **options)
            wire = (
                {"content": output.content}
                if output.kind == "assistant_message"
                else {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": output.tool_call_id,
                            "type": "function",
                            "function": {"name": output.tool_name, "arguments": json.dumps(output.arguments)},
                        }
                    ],
                }
            )
            responses.append(json.dumps({"choices": [{"message": wire, "finish_reason": "stop"}]}))
            return output

        recorder.workspace_turn = capture
        return recorder

    with patch("app.services.assistant.get_assistant_provider", side_effect=provider):
        run_candidate_workspace_assistant_turn(
            session_id=session.id,
            request_message_id=message["message_id"],
            user=UserContext(
                role="candidate",
                user_id=session.candidate_id,
                organization_id=session.tenant_id,
                org_slug=session.tenant_id,
            ),
        )
    workspace.append_revision(
        artifact_id=artifact["artifact_id"],
        base_revision_id=workspace.get_artifact(artifact["artifact_id"])["latest_revision_id"],
        content="Later revision",
        created_by_actor="system",
    )
    workspace.append_message(
        session_id=str(session.id), role="assistant", body="Later reply", created_by_actor="assistant", metadata={}
    )
    workspace.create_artifact(
        session_id=str(session.id),
        artifact_type="md",
        title="later.md",
        content="Later",
        metadata={"path": "outputs/later.md"},
        created_by_actor="system",
    )
    records = {}
    with SessionLocal() as db:
        for name in (
            "sessions",
            "events",
            "artifacts",
            "artifact_revisions",
            "workspace_messages",
            "workspace_context_items",
            "workspace_tool_invocations",
            "changesets",
            "staged_outputs",
            "llm_calls",
        ):
            model = RAW_RECORD_CLASSES[name][0]
            key = model.id if name == "sessions" else model.session_id
            query = select(model).where(key == str(session.id))
            if name == "artifacts":
                query = query.order_by(model.created_at, model.artifact_id)
            elif name == "workspace_tool_invocations":
                # Match the research export order so row 0 is the carried pre-boundary read.
                query = query.order_by(model.created_at, model.assistant_turn_id, model.step_index, model.invocation_id)
            records[name] = [serialized_row(row) for row in db.scalars(query)]
    # SELECT without ORDER BY has no row order; the damage tests pick rows by position.
    records["events"].sort(key=lambda row: row["stream_position"])
    records["workspace_messages"].sort(key=lambda row: row["seq"])
    records["participants"] = [dict(id=PARTICIPANT_ID, session_id=str(session.id), attempt_index=1)]
    start = next(
        row
        for row in records["events"]
        if row["event_type"] == "assistant_turn_started"
        and row["payload"]["request_message_id"] == message["message_id"]
    )
    records["llm_calls"] = [
        dict(
            id=f"assistant-call-{index}",
            session_id=str(session.id),
            tenant_id=session.tenant_id,
            request_message_id=None,
            assistant_turn_id=None,
            purpose="candidate_workspace_assistant_turn",
            dimension=None,
            created_at=start["occurred_at"],
            prompt_messages=request,
            request_params=dict(tools=tool_names),
            raw_response_body=body,
        )
        for index, (request, tool_names, body) in enumerate(zip(requests, tools, responses, strict=True))
    ]
    assert len(records["llm_calls"]) == 2
    assert all(
        "shell" not in [tool["function"]["name"] for tool in row["request_params"]["tools"]]
        for row in records["llm_calls"]
    )
    source = tmp_path / "assistant-export"
    source.mkdir()
    for name, rows in records.items():
        (source / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    case = Case(
        id="assistant",
        agent="assistant",
        origin="hand_written",
        input=dict(export=str(source), pid=PARTICIPANT_ID, task=1, turn=2),
    )
    return case, records, artifact, message


def context(tmp_path):
    runtime = fixture_runtime(tmp_path)
    return ArmContext(
        "production",
        Path(__file__).resolve().parents[3],
        runtime,
        ProviderFactory(runtime, "assistant", dry_run=True, semaphore=BoundedSemaphore(2)),
        tmp_path / "frozen",
        dry_run=True,
    )


def test_freeze_excludes_later_workspace_state(assistant_export, tmp_path):
    case, records, artifact, message = assistant_export
    ctx = context(tmp_path)
    frozen = ADAPTER.freeze(case, ctx)
    assert frozen["message"]["message_id"] == message["message_id"]
    assert [row["body"] for row in frozen["workspace_messages"]] == ["Earlier request", "Earlier reply"]
    assert artifact["artifact_id"] in {row["artifact_id"] for row in frozen["artifacts"]}
    assert "later.md" not in {row["title"] for row in frozen["artifacts"]}
    assert [
        row["content"] for row in frozen["artifact_revisions"] if row["artifact_id"] == artifact["artifact_id"]
    ] == ["Before"]
    assert frozen["workspace_context_items"][0]["consumed_by_request_message_id"] is None
    assert frozen["workspace_tool_invocations"][0]["result"]["content"] == "Before"
    assert len([row for row in frozen["events"] if row["event_type"] == "workspace_deliverable_selection_changed"]) == 2
    assert not ctx.provider_factory.calls
    assert frozen["llm_calls"] == records["llm_calls"]


def test_scratch_identity_and_admin_boundary(tmp_path, monkeypatch):
    from scripts.prompt_lab.adapters.assistant_state import ScratchDatabase

    assert (
        ScratchDatabase(tmp_path / "one/run", "production").name
        != ScratchDatabase(tmp_path / "two/run", "production").name
    )
    monkeypatch.setenv("AIW_TEST_ADMIN_URL", "postgresql+psycopg://aiw:aiw@127.0.0.1:5432/aiw_test")
    assert ScratchDatabase(tmp_path, "production").admin.port == 5432
    for url in (
        "postgresql+psycopg://aiw:aiw@db.internal:5433/aiw_test",
        "mysql://aiw:aiw@127.0.0.1:5433/aiw_test",
    ):
        monkeypatch.setenv("AIW_TEST_ADMIN_URL", url)
        with pytest.raises(LabError, match="scratch_local_postgres_required"):
            ScratchDatabase(tmp_path, "production")


@pytest.mark.parametrize(
    "damage,code",
    [
        ("missing_revision", "assistant_revision_history_incomplete"),
        ("no_revision_before_turn", "assistant_state_unavailable"),
        ("purged_revision", "assistant_state_unavailable"),
        ("naive_timestamp", "assistant_state_unavailable"),
        ("message_role_mismatch", "assistant_state_unavailable"),
        ("message_seq_mismatch", "assistant_state_unavailable"),
        ("missing_context", "assistant_context_unavailable"),
        ("scope", "assistant_export_scope_mismatch"),
    ],
)
def test_freeze_rejects_unreconstructable_state(assistant_export, tmp_path, damage, code):
    from datetime import datetime, timedelta

    case, records, artifact, message = assistant_export
    source = Path(case.input["export"])
    if damage == "missing_file":
        (source / "workspace_tool_invocations.jsonl").unlink()
    else:
        if damage == "missing_revision":
            records["artifact_revisions"] = []
        elif damage in {"no_revision_before_turn", "purged_revision"}:
            for row in records["artifact_revisions"]:
                if row["artifact_id"] == artifact["artifact_id"]:
                    if damage == "no_revision_before_turn":
                        row["created_at"] = (
                            datetime.fromisoformat(message["created_at"]) + timedelta(days=1)
                        ).isoformat()
                    else:
                        row["content_purged_at"] = row["created_at"]
        elif damage == "naive_timestamp":
            start = next(row for row in records["events"] if row["event_type"] == "assistant_turn_started")
            start["occurred_at"] = datetime.fromisoformat(start["occurred_at"]).replace(tzinfo=None).isoformat()
        elif damage in {"message_role_mismatch", "message_seq_mismatch"}:
            event = next(row for row in records["events"] if row["event_type"] == "workspace_message_appended")
            if damage == "message_role_mismatch":
                event["payload"]["role"] = "assistant"
            else:
                event["payload"]["seq"] = -1
        elif damage == "missing_context":
            records["workspace_messages"][2]["metadata"]["context_item_ids"] = [str(uuid4())]
        elif damage == "event_gap":
            records["events"][0]["stream_position"] = 100
        elif damage == "missing_message_event":
            for row in records["events"]:
                if row["event_type"] == "workspace_message_appended":
                    row["event_type"] = "synthetic_unknown"
        else:
            # Later artifacts are excluded from the frozen state, regardless of row order.
            target = next(row for row in records["artifacts"] if row["artifact_id"] == artifact["artifact_id"])
            target["tenant_id"] = "wrong-tenant"
        for name, rows in records.items():
            (source / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
    with pytest.raises(LabError, match=code) as error:
        ADAPTER.freeze(case, context(tmp_path))
    assert error.value.status == "unavailable"


def lab_databases():
    from sqlalchemy import create_engine, text
    from scripts.prompt_lab.adapters.assistant_state import ScratchDatabase

    engine = create_engine(ScratchDatabase("inventory", "production").admin)
    try:
        with engine.connect() as db:
            return list(db.scalars(text("SELECT datname FROM pg_database WHERE datname LIKE 'aiw_lab_%'")))
    finally:
        engine.dispose()


@pytest.fixture
def assistant_repository(tmp_path, monkeypatch):
    from scripts.prompt_lab import runner

    repo = tmp_path / "repository"
    repo.mkdir()
    for directory in ("app", "alembic"):
        shutil.copytree(
            runner.HARNESS_TREE / "apps/api" / directory,
            repo / "apps/api" / directory,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
    for filename in ("apps/api/alembic.ini", "uv.lock"):
        shutil.copyfile(runner.HARNESS_TREE / filename, repo / filename)
    task_definitions(repo)
    (repo / "apps/api/scripts").mkdir()
    shutil.copyfile(
        runner.HARNESS_TREE / "apps/api/scripts/provision_runtime_role.py",
        repo / "apps/api/scripts/provision_runtime_role.py",
    )

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    git("init", "--initial-branch=main")
    git("add", ".")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Synthetic arm")
    monkeypatch.setattr(runner, "HARNESS_TREE", repo)
    return repo, git("rev-parse", "HEAD")


@pytest.mark.parametrize(
    "cleanup_failure,assistant_export,recorded_change",
    [
        (True, None, None),
        (False, "revision", None),
        (False, None, "tools"),
    ],
    indirect=["assistant_export"],
)
def test_compare_dry_run_parity_and_cleanup(
    assistant_export, assistant_repository, tmp_path, monkeypatch, cleanup_failure, recorded_change
):
    from scripts.prompt_lab import runner
    from scripts.prompt_lab.__main__ import main
    from test_prompt_lab_compare import assert_run_contract, assert_saved_prompts
    from scripts.prompt_lab.adapters.assistant_state import ScratchDatabase
    from prompt_lab_fixtures import save_export

    case = assistant_export[0]
    if recorded_change:
        calls = assistant_export[1]["llm_calls"]
        for call in calls:
            message = next(message for message in call["prompt_messages"] if message["role"] == "user")
            message["content"] = reorder_json_lines(message["content"])
        calls[1]["request_params"]["tools"] = []
        save_export(Path(case.input["export"]), assistant_export[1])
    repo, sha = assistant_repository
    runtime = tmp_path / "runtime.json"
    write_runtime(repo, sha, runtime)
    cases = tmp_path / "cases.yaml"
    cases.write_text(yaml.safe_dump([case.model_dump(mode="json")]))
    if cleanup_failure:
        close = runner.Worker.close
        closed = []

        def fail_one(worker):
            close(worker)
            closed.append(worker)
            if len(closed) == 1:
                raise RuntimeError("synthetic cleanup error")

        monkeypatch.setattr(runner.Worker, "close", fail_one)
    out = tmp_path / f"compare-{uuid4().hex}"
    monkeypatch.setenv("AIW_SESSION_EXECUTOR_BACKEND", "docker")
    assert main(
        [
            "compare",
            "--production",
            sha,
            "--proposed",
            "main",
            "--cases",
            str(cases),
            "--runtime",
            str(runtime),
            "--out",
            str(out),
            "--dry-run",
            "--save-prompts",
            "--workers",
            "2",
        ]
    ) == (2 if cleanup_failure else 0)
    assert_run_contract(out)
    rows = [json.loads(path.read_text()) for path in (out / "results" / case.id).glob("*.json")]
    assert len(rows) == 4
    expected_parities = (
        ["reordered", "differs"]
        if recorded_change
        else ["equal", "equal"]
    )
    assert all(
        [call["prompt_parity"] for call in row["calls"]] == expected_parities
        for row in rows
        if row["arm"] == "production"
    )
    assert all(len(row["calls"]) == 2 for row in rows)
    assert all(
        [call["prompt_sha256"] for call in row["calls"]] == [call["prompt_sha256"] for call in rows[0]["calls"]]
        for row in rows
    )
    assert all(row["output"] == rows[0]["output"] for row in rows)
    if any(row["tool_name"] == "write" for row in assistant_export[1]["workspace_tool_invocations"]):
        assert rows[0]["output"]["outcome"] == "change_set"
        assert rows[0]["output"]["files_changed"] == [
            dict(id=assistant_export[2]["artifact_id"], title="note.md", content="After")
        ]
    assert all(ScratchDatabase(out, arm).name not in lab_databases() for arm in ("production", "proposed"))
    assert all(not ScratchDatabase(out, arm).artifacts_dir.exists() for arm in ("production", "proposed"))
    assert {row["status"] for row in rows} == {"ok"}
    assert_saved_prompts(out, assistant_export[1]["llm_calls"])
    if cleanup_failure:
        assert len(closed) == 2
        assert json.loads((out / "manifest.json").read_text())["cleanup_errors"]


@pytest.mark.parametrize("ending", ["success", "adapter_error", "sigterm", "sigint", "sigkill"])
def test_worker_reclaims_stale_database_and_cleans_every_exit(tmp_path, ending, request):
    from sqlalchemy import create_engine, text
    from scripts.prompt_lab import runner
    from scripts.prompt_lab.adapters.assistant_state import ScratchDatabase
    from scripts.prompt_lab.guard import RateLimitGuard

    scratch = ScratchDatabase(tmp_path / f"lifecycle-{uuid4().hex}", "production")
    request.addfinalizer(scratch.drop)
    scratch.create()
    stale_file = scratch.artifacts_dir / "stale.csv"
    stale_file.write_text("count\n1\n")
    engine = create_engine(scratch.owner_url)
    try:
        with engine.begin() as db:
            db.execute(text("CREATE TABLE stale_run_marker (id integer)"))
    finally:
        engine.dispose()
    mp = multiprocessing.get_context("spawn")
    worker = runner.Worker(
        mp,
        runner.HARNESS_TREE,
        RateLimitGuard(mp),
        scratch,
        environment=fixture_runtime(tmp_path)["environment"]["api"],
    )
    try:
        assert scratch.artifacts_dir.is_relative_to(tmp_path)
        assert scratch.artifacts_dir.stat().st_mode & 0o777 == 0o700
        assert not stale_file.exists()
        (scratch.artifacts_dir / "fixture.csv").write_text("count\n1\n")
        engine = create_engine(scratch.owner_url)
        try:
            with engine.connect() as db:
                assert db.scalar(text("SELECT to_regclass('stale_run_marker')")) is None
                assert db.scalar(text("SELECT version_num FROM alembic_version"))
        finally:
            engine.dispose()
        if ending == "adapter_error":
            source = tmp_path / "broken-export"
            source.mkdir()
            case = Case(
                id="broken",
                agent="assistant",
                origin="hand_written",
                input=dict(export=str(source), pid="P01", task=1, turn=1),
            )
            config = dict(
                arm="production",
                arm_sha="a" * 40,
                tree=str(runner.HARNESS_TREE),
                harness_sha="a" * 40,
                runtime=context(tmp_path).runtime,
                out=str(tmp_path / "out"),
                repeats=1,
                workers=1,
                dry_run=True,
            )
            worker.send(action="freeze", cases=[case.model_dump()], config=config)
            assert worker.receive()["broken"]["status"] == "unavailable"
        elif ending in {"sigterm", "sigint", "sigkill"}:
            os.kill(worker.process.pid, getattr(signal, ending.upper()))
            worker.process.join(5)
            assert not worker.process.is_alive()
            if ending != "sigkill":
                assert scratch.name not in lab_databases()
                assert not scratch.artifacts_dir.exists()
    finally:
        worker.close()
    assert scratch.name not in lab_databases()
    assert not scratch.artifacts_dir.exists()


def test_freeze_uses_turn_start_and_rejects_missing_ambiguous_boundary(assistant_export, tmp_path):
    from datetime import datetime
    from prompt_lab_fixtures import save_export

    case, records, artifact, message = assistant_export
    start = next(
        row
        for row in records["events"]
        if row["event_type"] == "assistant_turn_started"
        and row["payload"]["request_message_id"] == message["message_id"]
    )
    appended_at = datetime.fromisoformat(message["created_at"])
    start_at = datetime.fromisoformat(start["occurred_at"])
    revision = next(row for row in records["artifact_revisions"] if row["content"] == "Later revision")
    revision["created_at"] = (appended_at + (start_at - appended_at) / 2).isoformat()
    save_export(Path(case.input["export"]), records)
    frozen = ADAPTER.freeze(case, context(tmp_path))
    file = next(row for row in frozen["artifacts"] if row["artifact_id"] == artifact["artifact_id"])
    assert file["latest_revision_id"] == revision["revision_id"]
    assert datetime.fromisoformat(frozen["boundary_at"]) == start_at
    start["event_type"] = "synthetic_unknown"
    save_export(Path(case.input["export"]), records)
    with pytest.raises(LabError, match="assistant_boundary_ambiguous"):
        ADAPTER.freeze(case, context(tmp_path))


def test_provisioner_comes_from_arm(assistant_repository, tmp_path):
    from scripts.prompt_lab.adapters.assistant_state import ScratchDatabase

    repo, _ = assistant_repository
    (repo / "apps/api/scripts/provision_runtime_role.py").write_text(
        'def provision_runtime_role(**kwargs):\n    raise RuntimeError("arm_role_provisioner")\n'
    )
    scratch = ScratchDatabase(tmp_path / "arm-schema", "production")
    try:
        scratch.create()
        with pytest.raises(RuntimeError, match="arm_role_provisioner"):
            scratch.migrate(repo)
    finally:
        scratch.drop()


@pytest.mark.parametrize("linked,overlap", [(False, False), (False, True), (True, True)])
def test_assistant_call_linkage_and_legacy_window(assistant_export, tmp_path, linked, overlap):
    from copy import deepcopy
    from prompt_lab_fixtures import save_export

    case, records, _, message = assistant_export
    original = deepcopy(records["llm_calls"])
    start = next(row for row in records["events"] if row["event_type"] == "assistant_turn_started")
    terminal = next(row for row in records["events"] if row["event_type"] == "assistant_turn_completed")
    if linked:
        for row in records["llm_calls"]:
            row.update(
                request_message_id=message["message_id"], assistant_turn_id=start["payload"]["assistant_turn_id"]
            )
    records["llm_calls"].extend(
        [
            {**original[0], "id": "outside", "created_at": records["events"][0]["occurred_at"]},
            {**original[0], "id": "another-purpose", "purpose": "feedback_assistant_chat"},
        ]
    )
    if overlap:
        for event in (start, terminal):
            copied = deepcopy(event)
            copied.update(id=str(uuid4()), stream_position=len(records["events"]) + 1)
            copied["payload"].update(assistant_turn_id="overlap", request_message_id="another-request")
            records["events"].append(copied)
    save_export(Path(case.input["export"]), records)
    if overlap and not linked:
        with pytest.raises(LabError, match="assistant_calls_ambiguous"):
            ADAPTER.freeze(case, context(tmp_path))
    else:
        frozen = ADAPTER.freeze(case, context(tmp_path))
        assert [row["id"] for row in frozen["llm_calls"]] == [row["id"] for row in original]


def test_assistant_mixed_legacy_and_linked_turns(assistant_export, tmp_path):
    from copy import deepcopy
    from datetime import datetime, timedelta
    from scripts.prompt_lab.adapters.assistant_state import turn_calls

    _, records, _, message = assistant_export
    original = deepcopy(records["llm_calls"])
    start = next(row for row in records["events"] if row["event_type"] == "assistant_turn_started")
    terminal = next(row for row in records["events"] if row["event_type"] == "assistant_turn_completed")
    for event in (start, terminal):
        copied = deepcopy(event)
        copied.update(
            stream_position=len(records["events"]) + 1,
            occurred_at=(datetime.fromisoformat(event["occurred_at"]) + timedelta(hours=1)).isoformat(),
        )
        copied["payload"].update(assistant_turn_id="linked-turn", request_message_id="linked-request")
        records["events"].append(copied)
    linked = [
        {
            **row,
            "id": f"linked-{row['id']}",
            "request_message_id": "linked-request",
            "created_at": records["events"][-2]["occurred_at"],
        }
        for row in original
    ]
    calls = [*original, *linked]
    assert turn_calls(calls, records["events"], message["message_id"]) == original
    assert turn_calls(calls, records["events"], "linked-request") == linked
