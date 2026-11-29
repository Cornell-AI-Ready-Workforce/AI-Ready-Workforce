"""Shared prompt lab test helpers: synthetic exports, cases, runtimes and an offline completion.

The task-definition snapshots exercise deployment environment parsing offline and hold no secret values.
"""

from pathlib import Path
import json
import shutil
import subprocess

import pytest


PARTICIPANT_ID = "00000000-0000-0000-0000-000000000004"


def reorder_json_lines(text):
    lines = text.split("\n")
    for index, line in enumerate(lines):
        try:
            value = json.loads(line, object_pairs_hook=lambda pairs: dict(reversed(pairs)))
        except ValueError:
            continue
        if isinstance(value, (dict, list)):
            lines[index] = json.dumps(value, ensure_ascii=False)
    reordered = "\n".join(lines)
    assert reordered != text
    return reordered


def offline_completion(**kwargs):
    from app.providers.llm_call_context import LLMCallContext
    from app.providers.smoke_provider import SmokeProvider
    from scripts.prompt_lab.providers import ACTIVE_CALL

    prompt = next(item["content"] for item in kwargs["messages"] if item["role"] == "user")
    response = SmokeProvider(agent_type="evaluator").evaluate_structured(
        prompt,
        response_schema=kwargs["response_format"]["json_schema"]["schema"],
        context=LLMCallContext(tenant_id="test", purpose=ACTIVE_CALL.get()["purpose"]),
    )
    return dict(model=kwargs["model"], choices=[dict(message=dict(content=response.content), finish_reason="stop")])


def task_definitions(repo):
    directory = repo / "deploy/aws/ecs/task-definitions"
    directory.mkdir(parents=True, exist_ok=True)
    for service in ("api", "worker"):
        shutil.copyfile(
            Path(__file__).parent / "fixtures/prompt_lab/task-definitions" / f"{service}.json",
            directory / f"{service}.json",
        )


def fixture_runtime(tmp_path, policy=None):
    from scripts.prompt_lab.runtime import build_runtime, production_environment

    repo = tmp_path / "runtime-repository"

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    if not repo.exists():
        repo.mkdir(parents=True)
        task_definitions(repo)
        git("init", "--initial-branch=main")
        git("add", ".")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Synthetic runtime")
    sha = git("rev-parse", "HEAD")
    return build_runtime(sha, policy, environment=production_environment(repo, sha))


def write_runtime(repo, sha, path):
    """Write the manifest of `runner.runtime_manifest` without the cost of a worker process."""
    from scripts.prompt_lab.runtime import build_runtime, production_environment

    path.write_text(json.dumps(build_runtime(sha, environment=production_environment(repo, sha))))


def case_for(directory, turn=2):
    from scripts.prompt_lab.cases import Case

    return Case(
        id="assistant",
        agent="assistant",
        origin="hand_written",
        input=dict(export=str(directory), pid=PARTICIPANT_ID, task=1, turn=turn),
    )


def save_export(directory, records):
    if directory.suffix == ".zip":
        from zipfile import ZipFile

        with ZipFile(directory, "w") as archive:
            archive.writestr("manifest.json", json.dumps(dict(export_kind="raw", layout="per_run_record_class_jsonl")))
            for name, rows in records.items():
                archive.writestr(f"records/{name}.jsonl", "".join(json.dumps(row) + "\n" for row in rows))
        return
    for name, rows in records.items():
        (directory / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


@pytest.fixture
def export(tmp_path):
    """A raw export of one synthetic session and its participant."""
    from uuid import UUID

    session_id = str(UUID(int=1))
    session = dict(
        id=session_id,
        tenant_id="test",
        candidate_id=f"assessment_{PARTICIPANT_ID.replace('-', '')}",
        task_family_id=str(UUID(int=2)),
        policy={
            "workspace_runtime": "candidate_workspace",
            "assessment_participant_id": PARTICIPANT_ID,
            "attempt_index": 1,
        },
        instrument_snapshot=dict(snapshot_version="1.0", attempt={"index": 1, "key": "attempt_1"}),
        final_response="Final documents",
    )
    records = {
        "sessions": [session],
        "participants": [
            dict(id=PARTICIPANT_ID, session_id=session_id, attempt_group_id=str(UUID(int=6)), attempt_index=1)
        ],
    }
    directory = tmp_path / "export.zip"
    save_export(directory, records)
    return directory, records
