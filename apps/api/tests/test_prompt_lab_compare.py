from prompt_lab_fixtures import PARTICIPANT_ID, task_definitions, write_runtime
import hashlib
import json
import multiprocessing
import shutil
import subprocess
from zipfile import ZipFile

import pytest
import yaml

from prompt_lab_fixtures import export as export
from scripts.prompt_lab import runner
from scripts.prompt_lab.__main__ import main
from scripts.prompt_lab.cases import Case
from scripts.prompt_lab.trees import prepare_tree, resolve_ref
from test_prompt_lab_assistant import assistant_export as assistant_export, assistant_repository as assistant_repository
from scripts.prompt_lab.errors import LabError


@pytest.mark.parametrize("identity_source", ["policy", "participants", "blind"])
def test_operator_export_selects_each_attempt_and_rejects_missing_or_ambiguous(export, tmp_path, identity_source):
    from copy import deepcopy
    from types import SimpleNamespace
    from uuid import UUID
    from scripts.prompt_lab.packets import packet_scope

    _, records = export
    second = deepcopy(records["sessions"][0])
    second_pid = str(UUID(int=5))
    second["id"] = str(UUID(int=3))
    second["candidate_id"] = f"assessment_{second_pid.replace('-', '')}"
    second["policy"].update(assessment_participant_id=second_pid, attempt_index=2)
    second["instrument_snapshot"]["attempt"].update(index=2, key="attempt_2")
    records["sessions"].append(second)
    records["participants"].append(
        {**records["participants"][0], "id": second_pid, "session_id": second["id"], "attempt_index": 2}
    )
    if identity_source == "policy":
        records["participants"] = []
    elif identity_source == "participants":
        for session in records["sessions"]:
            session["policy"].pop("assessment_participant_id")
    else:
        blind = tmp_path / "blind"
        blind.mkdir()
        (blind / "index.csv").write_text(
            f"pid,t1_session,t2_session\nP01,{records['sessions'][0]['id']},{second['id']}\n"
        )

    archive = tmp_path / "operator-raw.zip"

    def save():
        with ZipFile(archive, "w") as zipped:
            zipped.writestr(
                "manifest.json",
                json.dumps(dict(export_schema_version="1.1", export_kind="raw", layout="per_run_record_class_jsonl")),
            )
            for name in ("sessions", "participants"):
                zipped.writestr(f"records/{name}.jsonl", "".join(json.dumps(row) + "\n" for row in records[name]))

    save()
    ctx = SimpleNamespace(arm="production", frozen_dir=tmp_path / "frozen")
    for task, pid, expected_id in ((1, PARTICIPANT_ID, records["sessions"][0]["id"]), (2, second_pid, second["id"])):
        case = Case(
            id="operator",
            agent="assistant",
            origin="hand_written",
            input=dict(export=str(archive), pid="P01" if identity_source == "blind" else pid, task=task, turn=1),
        )
        with packet_scope(case, ctx) as (selected, _):
            assert selected["id"] == expected_id
        missing = case.model_copy(update={"input": {**case.input, "pid": str(UUID(int=99))}})
        with pytest.raises(LabError, match="^export_session_missing_or_ambiguous$") as error:
            with packet_scope(missing, ctx):
                pytest.fail("unknown participant selected")
        assert error.value.status == "unavailable"

    # A matching identity or blind index cannot override the snapshot's task.
    second["instrument_snapshot"]["attempt"]["index"] = 1
    save()
    with pytest.raises(LabError, match="^export_session_missing_or_ambiguous$"):
        with packet_scope(case, ctx):
            pytest.fail("wrong task selected")
    second["instrument_snapshot"]["attempt"]["index"] = 2
    duplicate = deepcopy(second)
    if identity_source != "blind":
        duplicate["id"] = str(UUID(int=7))
        records["participants"].append(dict(id=second_pid, session_id=duplicate["id"]))
    records["sessions"].append(duplicate)
    save()
    with pytest.raises(LabError, match="^export_session_missing_or_ambiguous$"):
        with packet_scope(case, ctx):
            pytest.fail("ambiguous session selected")


@pytest.mark.parametrize("identity_source", ["candidate_id", "participant_label", "participant_candidate"])
def test_blind_packet_identity_matches_remain_supported(export, tmp_path, identity_source):
    from types import SimpleNamespace
    from scripts.prompt_lab.packets import packet_scope

    _, records = export
    session = records["sessions"][0]
    if identity_source == "candidate_id":
        session["candidate_id"] = "P01"
    elif identity_source == "participant_label":
        session["policy"]["participant_label"] = "P01"
    else:
        records["participants"] = [dict(id="P01", candidate_id=session["candidate_id"])]
    archive = tmp_path / "blind-packet.zip"
    with ZipFile(archive, "w") as zipped:
        zipped.writestr("manifest.json", json.dumps(dict(export_kind="raw", layout="per_run_record_class_jsonl")))
        for name in ("sessions", "participants"):
            zipped.writestr(f"records/{name}.jsonl", "".join(json.dumps(row) + "\n" for row in records[name]))
    case = Case(
        id="blind", agent="assistant", origin="hand_written", input=dict(export=str(archive), pid="P01", task=1, turn=1)
    )
    with packet_scope(case, SimpleNamespace(arm="production", frozen_dir=tmp_path / "frozen")) as (selected, _):
        assert selected["id"] == session["id"]


@pytest.fixture
def repository(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    actual = runner.HARNESS_TREE
    shutil.copytree(
        actual / "apps/api/app", repo / "apps/api/app", ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
    )
    shutil.copyfile(actual / "uv.lock", repo / "uv.lock")
    task_definitions(repo)
    decoy = repo / "apps/api/scripts/rescore_export.py"
    decoy.parent.mkdir(parents=True)
    decoy.write_text('raise RuntimeError("arm_scripts_imported")\n')

    def git(*args):
        return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()

    git("init", "--initial-branch=main")
    git("add", ".")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Synthetic arm")
    sha = git("rev-parse", "HEAD")
    monkeypatch.setattr(runner, "HARNESS_TREE", repo)
    return repo, sha


def test_worktree_reuse_and_dirty_rejection(repository):
    repo, sha = repository
    tree = prepare_tree(repo, sha)
    assert prepare_tree(repo, sha) == tree
    assert resolve_ref(repo, "main") == sha
    with pytest.raises(LabError, match="production_sha_required"):
        resolve_ref(repo, "main", production=True)
    (tree / "untracked.txt").write_text("fixture")
    with pytest.raises(LabError, match="dirty_arm_tree"):
        prepare_tree(repo, sha)


def test_runtime_command_applies_tenant_policy_without_environment_routes(repository, tmp_path, monkeypatch):
    _, sha = repository
    monkeypatch.setenv("AIW_MODEL_ASSISTANT", "gpt-5.3-codex")
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps(
            dict(
                model_provider=None,
                model_id="gemini/gemini-3.7-flash",
                reasoning_effort="high",
                thinking_budget_tokens=None,
            )
        )
    )
    destination = tmp_path / "runtime.json"
    assert main(["runtime", "--production", sha, "--out", str(destination), "--tenant-policy", str(policy)]) == 0
    runtime = json.loads(destination.read_text())
    assert runtime["agents"]["assistant"]["model"] == "gemini/gemini-3.7-flash"
    assert runtime["agents"]["assistant"]["reasoning_effort"] == "high"
    assert runtime["agents"]["assistant"]["route"] == "nto.gemini-3.7-flash"
    assert "purposes" not in runtime["agents"]["assistant"]


def test_compare_dry_run_reports_unavailable_cases_and_reuses_frozen_inputs(
    assistant_export, assistant_repository, tmp_path
):
    from scripts.prompt_lab.worker import error_fields

    child_pids = {process.pid for process in multiprocessing.active_children()}
    repo, sha = assistant_repository
    runtime_path = tmp_path / "runtime.json"
    runtime = runner.runtime_manifest(sha, runtime_path)
    assert runtime["agents"]["assistant"]["max_output_tokens"] == 65536
    write_runtime(repo, sha, tmp_path / "offline-runtime.json")
    assert json.loads((tmp_path / "offline-runtime.json").read_text()) == json.loads(runtime_path.read_text())
    source_case = assistant_export[0].model_dump(mode="json")
    cases = [
        source_case,
        dict(source_case, id="missing", input={**source_case["input"], "export": str(tmp_path / "absent.zip")}),
    ]
    cases_path = tmp_path / "cases.yaml"
    cases_path.write_text(yaml.safe_dump(cases))
    out = tmp_path / "run"
    (repo / "dirty-harness.txt").write_text("fixture")
    args = [
        "compare",
        "--production",
        sha,
        "--proposed",
        "main",
        "--cases",
        str(cases_path),
        "--runtime",
        str(runtime_path),
        "--out",
        str(out),
        "--dry-run",
        "--workers",
        "2",
    ]
    assert main(args) == 1
    rows = [json.loads(path.read_text()) for path in sorted((out / "results").rglob("*.json"))]
    assert len(rows) == 8
    assert {row["status"] for row in rows if row["case_id"] == source_case["id"]} == {"ok"}
    assert {row["failure_code"] for row in rows if row["case_id"] == "missing"} == {"input_missing"}
    frozen = {path: path.stat().st_mtime_ns for path in (out / "frozen").glob("*.json")}
    assert frozen
    assert main([*args, "--workers", "3", "--agents", "assistant"]) == 1
    assert {path: path.stat().st_mtime_ns for path in frozen} == frozen
    for path in out.rglob("*"):
        assert path.stat().st_mode & 0o777 == (0o700 if path.is_dir() else 0o600)
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["finished_at"] and manifest["calls"]
    assert manifest["run_id"] == out.name
    assert manifest["harness_dirty"] is True
    assert manifest["runtime"]["lab"]["workers"] == 3
    assert manifest["arms"] == {"production": {"ref": sha, "sha": sha}, "proposed": {"ref": "main", "sha": sha}}
    assert "ended_at" not in manifest and "arm_shas" not in manifest
    assert json.loads((out / "summary.json").read_text())["counts"] == {"ok": 4, "unavailable": 4}
    assert_run_contract(out)
    assert main([*args, "--repeats", "1"]) == 2
    assert main([*args, "--agents", "chat"]) == 2
    snapshot = yaml.safe_load((out / "cases.yaml").read_text())
    assert {case["id"] for case in snapshot} == {source_case["id"], "missing"}
    assert all(case["expect"] == dict(assertions=[], checklist=[], judgment="unreviewed") for case in snapshot)
    assert manifest["runtime"]["lab"]["agents"] == ["assistant"]
    assert manifest["case_set_sha256"] == hashlib.sha256(cases_path.read_bytes()).hexdigest()
    assert not (out / "prompts").exists()
    assert {process.pid for process in multiprocessing.active_children()} <= child_pids
    path = out / "results" / source_case["id"] / "production-1.json"
    valid = {**json.loads(path.read_text()), **error_fields(ImportError(name="app.services.candidate_workspace"))}
    path.write_text(json.dumps(valid))
    assert_run_contract(out)
    for change in (
        {"status": "ok"},
        {"failure_code": None},
        {"failure_code": 1},
        {"detail": "private text"},
        {"detail": {"name": "private text"}},
        {"detail": {"name": None}},
        {"detail": {"name": {"nested": "value"}}},
    ):
        path.write_text(json.dumps({**valid, **change}))
        with pytest.raises(AssertionError):
            assert_run_contract(out)


def test_compare_save_prompts_preserves_dry_run_results(assistant_export, assistant_repository, tmp_path):
    repo, sha = assistant_repository
    cases = tmp_path / "cases.yaml"
    cases.write_text(yaml.safe_dump([assistant_export[0].model_dump(mode="json")]))
    runtime = tmp_path / "runtime.json"
    write_runtime(repo, sha, runtime)
    results = []
    for save_prompts in (False, True):
        out = tmp_path / ("with-prompts" if save_prompts else "without-prompts")
        assert runner.compare(
            production=sha,
            proposed="main",
            cases_path=cases,
            runtime_path=runtime,
            out=out,
            workers=2,
            repeats=1,
            dry_run=True,
            save_prompts=save_prompts,
        )["counts"] == {"ok": 2}
        rows = []
        for path in sorted((out / "results").rglob("*.json")):
            row = json.loads(path.read_text())
            row.pop("wall_ms")
            for call in row["calls"]:
                call.pop("ms")
                call.pop("queue_ms")
            rows.append(row)
        results.append(rows)
        assert (out / "prompts").exists() == save_prompts
    assert all(row["display"] for row in results[0])
    assert results[0] == results[1]


def assert_saved_prompts(out, recorded):
    manifest = json.loads((out / "manifest.json").read_text())
    groups = [
        (path.parent.name, path.stem, json.loads(path.read_text())["calls"])
        for path in (out / "results").rglob("*.json")
    ] + [(case_id, "freeze", calls) for case_id, calls in manifest["freeze_calls"].items()]
    expected_files = set()
    for case_id, stage, calls in groups:
        directory = out / "prompts" / case_id / stage
        for index, call in enumerate(calls):
            files = list(directory.glob(f"{index:02d}-{call['purpose']}*.rendered.txt"))
            assert len(files) == 1
            rendered = files[0]
            expected_files.add(rendered)
            assert hashlib.sha256(rendered.read_bytes()).hexdigest() == call["prompt_sha256"]
            stored = rendered.with_name(rendered.name.replace(".rendered.txt", ".recorded.txt"))
            matches = [row for row in recorded if row["purpose"] == call["purpose"]]
            if stage.startswith("proposed-") or not matches:
                assert not stored.exists()
                continue
            expected_files.add(stored)
            assert stored.read_text() in {
                message["content"] for row in matches for message in row["prompt_messages"] if message["role"] == "user"
            }
            if call["prompt_parity"] in {"equal", "reordered", "differs"}:
                assert (rendered.read_bytes() == stored.read_bytes()) == (call["prompt_parity"] == "equal")
    assert {path for path in (out / "prompts").rglob("*") if path.is_file()} == expected_files
    for path in [out / "prompts", *(out / "prompts").rglob("*")]:
        assert path.stat().st_mode & 0o777 == (0o700 if path.is_dir() else 0o600)
    assert set(manifest["runtime"]["lab"]) == {"workers", "dry_run", "agents"}


def assert_run_contract(out):
    manifest = json.loads((out / "manifest.json").read_text())
    assert set(manifest) - {"cleanup_errors"} == {
        "run_id",
        "harness_sha",
        "harness_dirty",
        "case_set_sha256",
        "started_at",
        "finished_at",
        "repeats",
        "arms",
        "pack_sha256",
        "runtime",
        "calls",
        "freeze_calls",
    }
    assert manifest["finished_at"] is not None
    if "cleanup_errors" in manifest:
        assert all(set(error) == {"arm", "service", "failure_code"} for error in manifest["cleanup_errors"])
    call_keys = {
        "purpose",
        "mode",
        "model_served",
        "ms",
        "queue_ms",
        "attempts",
        "repaired",
        "prompt_sha256",
        "failure_code",
        "prompt_parity",
        "wire_model",
        "settings",
    }
    for case in yaml.safe_load((out / "cases.yaml").read_text()):
        assert set(case["expect"]) == {"assertions", "checklist", "judgment"}
        for arm in ("production", "proposed"):
            for repeat in range(1, manifest["repeats"] + 1):
                row = json.loads((out / "results" / case["id"] / f"{arm}-{repeat}.json").read_text())
                assert set(row) - {"detail"} == {
                    "case_id",
                    "agent",
                    "origin",
                    "arm",
                    "repeat",
                    "arm_sha",
                    "harness_sha",
                    "pack_sha256",
                    "status",
                    "failure_code",
                    "output",
                    "display",
                    "checks",
                    "calls",
                    "wall_ms",
                }
                if "detail" in row:
                    assert row["status"] != "ok" and isinstance(row["failure_code"], str) and row["failure_code"]
                    assert isinstance(row["detail"], dict)
                    assert all(
                        isinstance(key, str)
                        and key.isidentifier()
                        and isinstance(value, str)
                        and all(part.isidentifier() for part in value.split("."))
                        for key, value in row["detail"].items()
                    )
                for call in row["calls"]:
                    assert set(call) == call_keys
                    assert set(call["settings"]) == {
                        "reasoning_effort",
                        "request_timeout_seconds",
                        "max_retries",
                        "max_output_tokens",
                    }
                    assert call["mode"] in {"live", "dry_run"}
                    assert isinstance(call["model_served"], str)
                    if call["mode"] != "live":
                        assert call["model_served"] == ""
                    if call["mode"] != "dry_run" or arm == "proposed":
                        assert call["prompt_parity"] is None
    assert all(set(call) == call_keys for calls in manifest["freeze_calls"].values() for call in calls)


def test_compare_rejects_checkout_and_runtime_before_preparing_trees(repository, tmp_path, monkeypatch):
    repo, sha = repository
    cases = tmp_path / "cases.yaml"
    cases.write_text(
        yaml.safe_dump(
            [
                dict(
                    id="one",
                    agent="assistant",
                    origin="hand_written",
                    input=dict(export="missing", pid=PARTICIPANT_ID, task=1, turn=1),
                )
            ]
        )
    )
    runtime = tmp_path / "runtime.json"
    from prompt_lab_fixtures import fixture_runtime

    runtime.write_text(json.dumps({**fixture_runtime(tmp_path), "production_sha": "b" * 40}))

    def forbidden(*args):
        pytest.fail("prepared trees before validating input")

    monkeypatch.setattr(runner, "prepare_tree", forbidden)
    for out, code in ((repo / "run", "output_inside_checkout"), (tmp_path / "run", "runtime_production_sha_mismatch")):
        with pytest.raises(LabError, match=code):
            runner.compare(
                production=sha, proposed="main", cases_path=cases, runtime_path=runtime, out=out, dry_run=True
            )


def test_compare_records_private_pack_snapshot(assistant_export, assistant_repository, tmp_path):
    repo, sha = assistant_repository
    private = tmp_path / "private-pack"
    private.mkdir()
    (private / "marker.txt").write_text("fixture")
    cases = tmp_path / "cases.yaml"
    cases.write_text(yaml.safe_dump([dict(assistant_export[0].model_dump(mode="json"), id="one")]))
    runtime = tmp_path / "runtime.json"
    write_runtime(repo, sha, runtime)
    out = tmp_path / "private-run"
    summary = runner.compare(
        production=sha,
        proposed="main",
        cases_path=cases,
        runtime_path=runtime,
        out=out,
        repeats=1,
        dry_run=True,
        pack=str(private),
    )
    assert summary["counts"] == {"ok": 1, "failed": 1}
    from scripts.prompt_lab.cases import content_hash

    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["runtime"]["pack_snapshots"] == {"one": dict(path=str(private), sha256=content_hash(private))}
    assert manifest["pack_sha256"]["production"]["one"] == {}
    assert manifest["pack_sha256"]["proposed"]["one"] == {"marker.txt": hashlib.sha256(b"fixture").hexdigest()}
    assert_run_contract(out)
