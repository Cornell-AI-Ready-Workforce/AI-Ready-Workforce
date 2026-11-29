import base64
import hashlib
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from app.services import session_executor
from app.services.session_executor import (
    DockerSessionExecutor,
    ExecutionActor,
    LocalSubprocessSessionExecutor,
    PythonExecutionRequest,
    ShellExecutionError,
    ShellExecutionRequest,
    ShellWorkspaceFile,
    SessionExecutorError,
    get_session_executor,
)
from app.services.python_sandbox import PythonSandboxValidationError


@pytest.fixture(autouse=True)
def non_root_host_identity(monkeypatch):
    # Pin an unprivileged identity so the tests also work in root containers,
    # where the shell executor would reject the real identity.
    monkeypatch.setattr(session_executor.os, "geteuid", lambda: 1000)
    monkeypatch.setattr(session_executor.os, "getegid", lambda: 1000)


@pytest.fixture()
def disabled_session_executor_config(monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setenv("AIW_SESSION_EXECUTOR_BACKEND", "disabled")
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def test_docker_session_executor_uses_deny_by_default_runtime_flags(client):
    captured: dict[str, object] = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["payload"] = json.loads(kwargs["input"])
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"ok": True, "stdout": "hello\n", "artifacts": []}),
            stderr="",
        )

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )

    result = executor.run_python(
        PythonExecutionRequest(
            session_id="session-1",
            actor=ExecutionActor(actor_type="candidate", actor_id="candidate_1"),
            segments=["print('hello')"],
        )
    )

    command = captured["command"]
    assert isinstance(command, list)
    assert "--network=none" in command
    assert "--read-only" in command
    assert "--security-opt" in command
    assert "no-new-privileges" in command
    assert "--cap-drop" in command
    assert "ALL" in command
    assert "--pids-limit" in command
    assert "--cpus" in command
    assert command[command.index("--cpus") + 1] == "1"
    assert "--memory" in command
    assert command[command.index("--memory") + 1] == "512m"
    assert command[command.index("--pids-limit") + 1] == "64"
    assert "--user" in command
    assert command[command.index("--user") + 1] == "65534:65534"
    assert "--tmpfs" in command
    assert command[command.index("--tmpfs") + 1] == "/tmp:rw,nosuid,nodev,size=64m"
    assert "-i" in command
    assert "aiw-session-runtime:test" in command
    assert result["runtime_backend"] == "docker"


def test_docker_session_executor_payload_declares_candidate_packages_and_limits(client):
    captured: dict[str, object] = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["payload"] = json.loads(kwargs["input"])
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"ok": True, "stdout": "pandas\n", "artifacts": []}),
            stderr="",
        )

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )
    executor.run_python(
        PythonExecutionRequest(
            session_id="session-1",
            actor=ExecutionActor(actor_type="candidate", actor_id="candidate_1"),
            segments=["import pandas as pd\nprint(pd.__name__)"],
            timeout_seconds=7,
            memory_limit_bytes=256 * 1024 * 1024,
        )
    )

    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["segments"] == ["import pandas as pd\nprint(pd.__name__)"]
    assert payload["cpu_limit_seconds"] == 7
    assert payload["memory_limit_bytes"] == 256 * 1024 * 1024
    assert set(payload["allowed_import_roots"]) >= {
        "matplotlib",
        "numpy",
        "pandas",
        "seaborn",
        "sklearn",
    }


def test_docker_session_executor_mounts_runtime_inputs_readonly(client, tmp_path):
    dataset = tmp_path / "datasets" / "probe.csv"
    dataset.parent.mkdir()
    dataset.write_text("value\n1\n", encoding="utf-8")
    second_dataset = tmp_path / "other_datasets" / "probe2.csv"
    second_dataset.parent.mkdir()
    second_dataset.write_text("value\n2\n", encoding="utf-8")
    captured: dict[str, object] = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["payload"] = json.loads(kwargs["input"])
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"ok": True, "stdout": "mounted\n", "artifacts": []}),
            stderr="",
        )

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )
    executor.run_python(
        PythonExecutionRequest(
            session_id="session-1",
            actor=ExecutionActor(actor_type="candidate", actor_id="candidate_1"),
            segments=["print(DATASETS['probe'], DATASETS['probe2'])"],
            dataset_paths={"probe": str(dataset), "probe2": str(second_dataset)},
        )
    )

    command = captured["command"]
    assert isinstance(command, list)
    mount_args = [command[index + 1] for index, item in enumerate(command) if item == "--mount"]
    assert f"type=bind,src={dataset.parent.resolve()},dst=/workspace/mounts/m0,readonly" in mount_args
    assert f"type=bind,src={second_dataset.parent.resolve()},dst=/workspace/mounts/m1,readonly" in mount_args
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["dataset_paths"] == {
        "probe": "/workspace/mounts/m0/probe.csv",
        "probe2": "/workspace/mounts/m1/probe2.csv",
    }


def test_docker_shell_executor_uses_readonly_snapshot_and_ephemeral_work(client):
    generated_content = b"draft report\n"
    captured: dict[str, object] = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        captured["payload"] = json.loads(kwargs["input"])
        mount_args = [
            command[index + 1]
            for index, item in enumerate(command)
            if item == "--mount"
        ]
        workspace_mount = next(item for item in mount_args if "dst=/workspace" in item)
        snapshot_root = Path(workspace_mount.split("src=", 1)[1].split(",dst=", 1)[0])
        captured["snapshot_root"] = snapshot_root
        captured["snapshot_content"] = (snapshot_root / "sources" / "input.txt").read_bytes()
        captured["snapshot_mode"] = (snapshot_root / "sources" / "input.txt").stat().st_mode & 0o777
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "ok": True,
                    "exit_code": 0,
                    "stdout": "done\n",
                    "stderr": "",
                    "stdout_truncated": False,
                    "stderr_truncated": False,
                    "generated_files": [
                        {
                            "path": "report.txt",
                            "content_base64": base64.b64encode(generated_content).decode("ascii"),
                            "size_bytes": len(generated_content),
                            "sha256": hashlib.sha256(generated_content).hexdigest(),
                        }
                    ],
                    "error": None,
                }
            ),
            stderr="",
        )

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )
    result = executor.run_shell(
        ShellExecutionRequest(
            session_id="session-1",
            actor=ExecutionActor(actor_type="ai_assistant", actor_id="ai_assistant"),
            command="cat /workspace/sources/input.txt > report.txt",
            workspace_files=(
                ShellWorkspaceFile(path="sources/input.txt", content=b"source material\n"),
            ),
        )
    )

    command = captured["command"]
    assert isinstance(command, list)
    assert "--network=none" in command
    assert "--read-only" in command
    assert command[command.index("--cap-drop") + 1] == "ALL"
    assert command[command.index("--security-opt") + 1] == "no-new-privileges"
    host_identity = f"{session_executor.os.geteuid()}:{session_executor.os.getegid()}"
    assert command[command.index("--user") + 1] == host_identity
    assert command[command.index("--cpus") + 1] == "1"
    assert command[command.index("--memory") + 1] == "512m"
    assert command[command.index("--pids-limit") + 1] == "64"
    tmpfs_args = [command[index + 1] for index, item in enumerate(command) if item == "--tmpfs"]
    assert "/tmp:rw,nosuid,nodev,size=64m" in tmpfs_args
    assert (
        "/work:rw,nosuid,nodev,size=64m,mode=0700,"
        f"uid={session_executor.os.geteuid()},gid={session_executor.os.getegid()}"
    ) in tmpfs_args
    mount_args = [command[index + 1] for index, item in enumerate(command) if item == "--mount"]
    assert any(item.endswith("dst=/workspace,readonly") for item in mount_args)
    assert command[-3:-1] == ["python", "-c"]
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["command"] == "cat /workspace/sources/input.txt > report.txt"
    assert payload["cwd"] == "/work"
    assert payload["stdout_limit_bytes"] == 64 * 1024
    assert payload["stderr_limit_bytes"] == 64 * 1024
    assert payload["max_output_directories"] == 256
    assert payload["max_output_depth"] == 16
    assert payload["max_output_entries"] == 1024
    assert captured["snapshot_content"] == b"source material\n"
    assert captured["snapshot_mode"] == 0o400
    assert not (captured["snapshot_root"]).exists()
    assert result["ok"] is True
    assert result["runtime_backend"] == "docker"
    assert result["generated_files"][0]["path"] == "report.txt"
    assert result["generated_files"][0]["content_base64"] == base64.b64encode(
        generated_content
    ).decode("ascii")


def test_docker_shell_executor_forcibly_cleans_up_timed_out_container(
    client,
):
    container_id = "a" * 64
    captured: dict[str, object] = {}

    def fake_run(command, **kwargs):
        if command[1] == "run":
            cidfile_path = Path(command[command.index("--cidfile") + 1])
            cidfile_path.write_text(container_id, encoding="utf-8")
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        captured["cleanup_command"] = command
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )

    with pytest.raises(ShellExecutionError, match="^shell_executor_timeout$"):
        executor.run_shell(
            ShellExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(
                    actor_type="ai_assistant",
                    actor_id="ai_assistant",
                ),
                command="sleep 60",
            )
        )

    assert captured["cleanup_command"] == ["docker", "rm", "-f", container_id]


def test_docker_shell_executor_rejects_privileged_host_identity(
    client,
    monkeypatch,
):
    monkeypatch.setattr(session_executor.os, "geteuid", lambda: 0)

    def fail_if_called(command, **kwargs):
        pytest.fail("privileged host identity must fail before Docker is invoked")

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fail_if_called,
    )

    with pytest.raises(
        ShellExecutionError,
        match="^shell_executor_host_identity_invalid$",
    ):
        executor.run_shell(
            ShellExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(
                    actor_type="ai_assistant",
                    actor_id="ai_assistant",
                ),
                command="printf forbidden",
            )
        )


def test_shell_executor_has_no_local_process_fallback(client):
    executor = LocalSubprocessSessionExecutor()

    with pytest.raises(ShellExecutionError, match="^shell_executor_docker_required$"):
        executor.run_shell(
            ShellExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(actor_type="ai_assistant", actor_id="ai_assistant"),
                command="printf local",
            )
        )


def test_docker_shell_executor_fails_closed_when_docker_is_unavailable(client):
    def missing_docker(command, **kwargs):
        raise FileNotFoundError("docker")

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=missing_docker,
    )

    with pytest.raises(ShellExecutionError, match="^shell_executor_docker_unavailable$"):
        executor.run_shell(
            ShellExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(actor_type="ai_assistant", actor_id="ai_assistant"),
                command="printf unavailable",
            )
        )


def test_docker_shell_executor_rejects_unsafe_generated_paths(client):
    content = b"escape"

    def fake_run(command, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "ok": True,
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "stdout_truncated": False,
                    "stderr_truncated": False,
                    "generated_files": [
                        {
                            "path": "../escape.txt",
                            "content_base64": base64.b64encode(content).decode("ascii"),
                            "size_bytes": len(content),
                            "sha256": hashlib.sha256(content).hexdigest(),
                        }
                    ],
                    "error": None,
                }
            ),
            stderr="",
        )

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )

    with pytest.raises(ShellExecutionError, match="^shell_output_path_invalid$"):
        executor.run_shell(
            ShellExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(actor_type="ai_assistant", actor_id="ai_assistant"),
                command="printf escape",
            )
        )


def test_docker_shell_executor_defensively_bounds_returned_output(client):
    def fake_run(command, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "ok": True,
                    "exit_code": 0,
                    "stdout": "x" * (64 * 1024 + 10),
                    "stderr": "y" * (64 * 1024 + 10),
                    "stdout_truncated": False,
                    "stderr_truncated": False,
                    "generated_files": [],
                    "error": None,
                }
            ),
            stderr="",
        )

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )
    result = executor.run_shell(
        ShellExecutionRequest(
            session_id="session-1",
            actor=ExecutionActor(actor_type="ai_assistant", actor_id="ai_assistant"),
            command="printf bounded",
        )
    )

    assert len(result["stdout"].encode("utf-8")) <= 64 * 1024
    assert len(result["stderr"].encode("utf-8")) <= 64 * 1024
    assert result["stdout_truncated"] is True
    assert result["stderr_truncated"] is True


def test_docker_shell_executor_rejects_unbounded_timeout_before_docker(client):
    def fail_if_called(command, **kwargs):
        pytest.fail("invalid timeout must fail before Docker is invoked")

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fail_if_called,
    )

    with pytest.raises(ShellExecutionError, match="^shell_timeout_invalid$"):
        executor.run_shell(
            ShellExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(actor_type="ai_assistant", actor_id="ai_assistant"),
                command="printf timeout",
                timeout_seconds=31,
            )
        )


def test_docker_shell_executor_rejects_workspace_path_conflicts_before_docker(client):
    def fail_if_called(command, **kwargs):
        pytest.fail("conflicting snapshot paths must fail before Docker is invoked")

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fail_if_called,
    )

    with pytest.raises(ShellExecutionError, match="^shell_workspace_path_conflict$"):
        executor.run_shell(
            ShellExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(actor_type="ai_assistant", actor_id="ai_assistant"),
                command="printf conflict",
                workspace_files=(
                    ShellWorkspaceFile(path="reports", content=b"file"),
                    ShellWorkspaceFile(path="reports/draft.txt", content=b"nested"),
                ),
            )
        )


def test_docker_shell_executor_caps_generated_file_count(client, monkeypatch):
    monkeypatch.setattr(session_executor, "SHELL_MAX_GENERATED_FILES", 1)
    content = b"file"
    encoded = base64.b64encode(content).decode("ascii")
    digest = hashlib.sha256(content).hexdigest()

    def fake_run(command, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "ok": True,
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "stdout_truncated": False,
                    "stderr_truncated": False,
                    "generated_files": [
                        {
                            "path": "one.txt",
                            "content_base64": encoded,
                            "size_bytes": len(content),
                            "sha256": digest,
                        },
                        {
                            "path": "two.txt",
                            "content_base64": encoded,
                            "size_bytes": len(content),
                            "sha256": digest,
                        },
                    ],
                    "error": None,
                }
            ),
            stderr="",
        )

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )

    with pytest.raises(ShellExecutionError, match="^shell_output_file_count_exceeded$"):
        executor.run_shell(
            ShellExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(actor_type="ai_assistant", actor_id="ai_assistant"),
                command="printf count",
            )
        )


def test_docker_shell_executor_caps_generated_file_size(client, monkeypatch):
    monkeypatch.setattr(session_executor, "SHELL_MAX_GENERATED_FILE_BYTES", 4)
    content = b"large"

    def fake_run(command, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "ok": True,
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "stdout_truncated": False,
                    "stderr_truncated": False,
                    "generated_files": [
                        {
                            "path": "large.txt",
                            "content_base64": base64.b64encode(content).decode("ascii"),
                            "size_bytes": len(content),
                            "sha256": hashlib.sha256(content).hexdigest(),
                        }
                    ],
                    "error": None,
                }
            ),
            stderr="",
        )

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )

    with pytest.raises(ShellExecutionError, match="^shell_output_file_size_exceeded$"):
        executor.run_shell(
            ShellExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(actor_type="ai_assistant", actor_id="ai_assistant"),
                command="printf size",
            )
        )


@pytest.mark.parametrize(
    "error_code",
    [
        "shell_output_depth_exceeded",
        "shell_output_directory_count_exceeded",
        "shell_output_entry_count_exceeded",
        "shell_output_scan_timeout",
    ],
)
def test_docker_shell_executor_surfaces_bounded_output_scan_failures(
    client,
    error_code,
):
    def fake_run(command, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "ok": False,
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "stdout_truncated": False,
                    "stderr_truncated": False,
                    "generated_files": [],
                    "error": error_code,
                }
            ),
            stderr="",
        )

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )

    with pytest.raises(ShellExecutionError, match=f"^{error_code}$"):
        executor.run_shell(
            ShellExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(
                    actor_type="ai_assistant",
                    actor_id="ai_assistant",
                ),
                command="printf bounded",
            )
        )


def test_docker_shell_executor_rejects_inconsistent_container_result(client):
    def fake_run(command, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {
                    "ok": True,
                    "exit_code": 0,
                    "stdout": "",
                    "stderr": "",
                    "stdout_truncated": False,
                    "stderr_truncated": False,
                    "generated_files": [],
                    "error": "shell_non_zero_exit",
                }
            ),
            stderr="",
        )

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )

    with pytest.raises(ShellExecutionError, match="^shell_executor_invalid_result$"):
        executor.run_shell(
            ShellExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(actor_type="ai_assistant", actor_id="ai_assistant"),
                command="printf inconsistent",
            )
        )


def test_session_executor_rejects_unknown_backend_without_fallback(client, monkeypatch):
    monkeypatch.setenv("AIW_SESSION_EXECUTOR_BACKEND", "unknown")
    from app.core.config import get_settings

    get_settings.cache_clear()
    try:
        with pytest.raises(SessionExecutorError, match="unsupported_session_executor_backend:unknown"):
            get_session_executor()
    finally:
        get_settings.cache_clear()


def test_get_session_executor_returns_disabled_executor(
    disabled_session_executor_config,
):
    executor = get_session_executor()

    assert isinstance(executor, session_executor.DisabledSessionExecutor)


def test_docker_session_executor_reports_container_failures_without_fallback(client):
    def fake_run(command, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="network should be denied")

    executor = DockerSessionExecutor(
        docker_binary="docker",
        image="aiw-session-runtime:test",
        run_command=fake_run,
    )

    with pytest.raises(PythonSandboxValidationError, match="session_executor_docker_failed:network should be denied"):
        executor.run_python(
            PythonExecutionRequest(
                session_id="session-1",
                actor=ExecutionActor(actor_type="candidate", actor_id="candidate_1"),
                segments=["print('no fallback')"],
            )
        )
