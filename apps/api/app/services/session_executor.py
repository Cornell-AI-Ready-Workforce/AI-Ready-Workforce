from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from app.core.config import get_settings
from app.services.python_sandbox import (
    ALLOWED_IMPORT_ROOTS,
    MAX_COMBINED_SOURCE_CHARS,
    MAX_SEGMENTS,
    PythonSandboxValidationError,
    _SANDBOX_RUNNER,
    resolve_dataset_path,
    run_python_sandbox,
    validate_python_code,
)


class SessionExecutorError(RuntimeError):
    pass


class SessionExecutorDisabledError(SessionExecutorError):
    pass


class ShellExecutionError(SessionExecutorError):
    pass


SHELL_STDOUT_LIMIT_BYTES = 64 * 1024
SHELL_STDERR_LIMIT_BYTES = 64 * 1024
SHELL_MAX_GENERATED_FILES = 32
SHELL_MAX_GENERATED_FILE_BYTES = 1024 * 1024
SHELL_MAX_GENERATED_TOTAL_BYTES = 8 * 1024 * 1024
SHELL_MAX_WORKSPACE_FILES = 512
SHELL_MAX_WORKSPACE_FILE_BYTES = 4 * 1024 * 1024
SHELL_MAX_WORKSPACE_TOTAL_BYTES = 32 * 1024 * 1024
SHELL_MAX_COMMAND_CHARS = 16 * 1024
SHELL_MAX_PATH_BYTES = 512
SHELL_MAX_TIMEOUT_SECONDS = 30
SHELL_MAX_OUTPUT_DIRECTORIES = 256
SHELL_MAX_OUTPUT_DEPTH = 16
SHELL_MAX_OUTPUT_ENTRIES = 1024


_DOCKER_CONTAINER_ID_RE = re.compile(r"^[0-9a-f]{12,64}$")


_SHELL_RUNNER = r"""
import base64
import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time


def _bounded_text(value, limit):
    raw = value or b""
    truncated = len(raw) > limit
    return raw[:limit].decode("utf-8", errors="replace"), truncated


def _stop_children():
    try:
        names = os.listdir("/proc")
    except OSError:
        return
    own_pid = os.getpid()
    for name in names:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid in {1, own_pid}:
            continue
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _relative_output_path(root, full_path, max_path_bytes):
    relative = os.path.relpath(full_path, root).replace(os.sep, "/")
    parts = relative.split("/")
    if (
        not relative
        or relative.startswith("/")
        or any(part in {"", ".", ".."} for part in parts)
        or len(relative.encode("utf-8")) > max_path_bytes
    ):
        raise ValueError("shell_output_path_invalid")
    return relative


def _check_deadline(deadline):
    if time.monotonic() >= deadline:
        raise ValueError("shell_output_scan_timeout")


def _collect_files(root, payload, deadline):
    files = []
    total_size = 0
    directory_count = 0
    entry_count = 0
    max_files = int(payload["max_generated_files"])
    max_file_bytes = int(payload["max_generated_file_bytes"])
    max_total_bytes = int(payload["max_generated_total_bytes"])
    max_path_bytes = int(payload["max_path_bytes"])
    max_directories = int(payload["max_output_directories"])
    max_depth = int(payload["max_output_depth"])
    max_entries = int(payload["max_output_entries"])
    directories = [(root, 0)]
    while directories:
        _check_deadline(deadline)
        directory, depth = directories.pop()
        directory_count += 1
        if directory_count > max_directories:
            raise ValueError("shell_output_directory_count_exceeded")
        if depth > max_depth:
            raise ValueError("shell_output_depth_exceeded")
        try:
            iterator = os.scandir(directory)
        except OSError as exc:
            raise ValueError("shell_output_path_invalid") from exc
        with iterator:
            entries = []
            for entry in iterator:
                _check_deadline(deadline)
                entry_count += 1
                if entry_count > max_entries:
                    raise ValueError("shell_output_entry_count_exceeded")
                entries.append(entry)
        entries.sort(key=lambda entry: entry.name)
        child_directories = []
        for entry in entries:
            _check_deadline(deadline)
            full_path = entry.path
            try:
                metadata = os.lstat(full_path)
            except OSError as exc:
                raise ValueError("shell_output_path_invalid") from exc
            if stat.S_ISLNK(metadata.st_mode):
                raise ValueError("shell_output_path_invalid")
            if stat.S_ISDIR(metadata.st_mode):
                if depth >= max_depth:
                    raise ValueError("shell_output_depth_exceeded")
                child_directories.append((full_path, depth + 1))
                continue
            if not stat.S_ISREG(metadata.st_mode):
                raise ValueError("shell_output_path_invalid")
            if len(files) >= max_files:
                raise ValueError("shell_output_file_count_exceeded")
            if metadata.st_size > max_file_bytes:
                raise ValueError("shell_output_file_size_exceeded")
            total_size += metadata.st_size
            if total_size > max_total_bytes:
                raise ValueError("shell_output_total_size_exceeded")
            path = _relative_output_path(root, full_path, max_path_bytes)
            with open(full_path, "rb") as handle:
                content = handle.read(max_file_bytes + 1)
            if len(content) != metadata.st_size or len(content) > max_file_bytes:
                raise ValueError("shell_output_file_size_exceeded")
            files.append(
                {
                    "path": path,
                    "content_base64": base64.b64encode(content).decode("ascii"),
                    "size_bytes": len(content),
                    "sha256": hashlib.sha256(content).hexdigest(),
                }
            )
        directories.extend(reversed(child_directories))
    return files


payload = json.load(sys.stdin)
deadline = time.monotonic() + int(payload["timeout_seconds"])
environment = {
    "AIW_WORK": "/work",
    "AIW_WORKSPACE": "/workspace",
    "HOME": "/work",
    "LANG": "C.UTF-8",
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "TMPDIR": "/tmp",
}
with tempfile.TemporaryFile(dir="/tmp") as stdout_file, tempfile.TemporaryFile(
    dir="/tmp"
) as stderr_file:
    process = subprocess.Popen(
        ["/bin/sh", "-lc", str(payload["command"])],
        cwd=str(payload["cwd"]),
        env=environment,
        stdout=stdout_file,
        stderr=stderr_file,
        start_new_session=True,
    )
    timed_out = False
    try:
        process.wait(timeout=max(0.001, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        _stop_children()
    stdout_file.seek(0)
    stderr_file.seek(0)
    stdout_bytes = stdout_file.read(int(payload["stdout_limit_bytes"]) + 1)
    stderr_bytes = stderr_file.read(int(payload["stderr_limit_bytes"]) + 1)

stdout, stdout_truncated = _bounded_text(stdout_bytes, int(payload["stdout_limit_bytes"]))
stderr, stderr_truncated = _bounded_text(stderr_bytes, int(payload["stderr_limit_bytes"]))
error = "shell_timeout" if timed_out else ("shell_non_zero_exit" if process.returncode else None)
generated_files = []
if error is None:
    try:
        generated_files = _collect_files("/work", payload, deadline)
    except ValueError as exc:
        error = str(exc)

print(
    json.dumps(
        {
            "ok": error is None,
            "exit_code": process.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "stdout_truncated": stdout_truncated,
            "stderr_truncated": stderr_truncated,
            "generated_files": generated_files if error is None else [],
            "error": error,
        },
        separators=(",", ":"),
    )
)
"""


@dataclass(frozen=True)
class ExecutionActor:
    actor_type: str
    actor_id: str


@dataclass(frozen=True)
class PythonExecutionRequest:
    session_id: str
    actor: ExecutionActor
    segments: list[str]
    template_id: str | None = None
    round_id: str | None = None
    dataset_id: str | None = None
    dataset_paths: dict[str, str] = field(default_factory=dict)
    timeout_seconds: int | None = None
    memory_limit_bytes: int = 512 * 1024 * 1024


@dataclass(frozen=True)
class ShellWorkspaceFile:
    path: str
    content: bytes


@dataclass(frozen=True)
class ShellExecutionRequest:
    session_id: str
    actor: ExecutionActor
    command: str
    workspace_files: tuple[ShellWorkspaceFile, ...] = ()
    timeout_seconds: int | None = None


class SessionExecutor:
    runtime_backend = "base"

    def require_available(self) -> None:
        return None

    def run_python(self, request: PythonExecutionRequest) -> dict[str, Any]:
        raise NotImplementedError

    def run_shell(self, request: ShellExecutionRequest) -> dict[str, Any]:
        raise ShellExecutionError("shell_executor_docker_required")

class DisabledSessionExecutor(SessionExecutor):
    runtime_backend = "disabled"

    def require_available(self) -> None:
        raise SessionExecutorDisabledError("session_executor_disabled")

    def run_python(self, request: PythonExecutionRequest) -> dict[str, Any]:
        raise SessionExecutorDisabledError("session_executor_disabled")

class LocalSubprocessSessionExecutor(SessionExecutor):
    runtime_backend = "local_subprocess"

    def run_python(self, request: PythonExecutionRequest) -> dict[str, Any]:
        result = run_python_sandbox(
            segments=request.segments,
            template_id=request.template_id,
            round_id=request.round_id,
            dataset_id=request.dataset_id,
            dataset_paths=request.dataset_paths,
            timeout_seconds=request.timeout_seconds or get_settings().session_executor_timeout_seconds,
            memory_limit_bytes=request.memory_limit_bytes,
        )
        return {**result, "runtime_backend": self.runtime_backend}


class DockerSessionExecutor(SessionExecutor):
    runtime_backend = "docker"

    def __init__(
        self,
        *,
        docker_binary: str | None = None,
        image: str | None = None,
        run_command: Callable[..., subprocess.CompletedProcess[str]] | None = None,
    ) -> None:
        settings = get_settings()
        self._docker_binary = docker_binary or settings.session_executor_docker_binary
        self._image = image or settings.session_executor_docker_image
        self._run_command = run_command or subprocess.run

    def run_python(self, request: PythonExecutionRequest) -> dict[str, Any]:
        payload = self._payload(request)
        payload, mounts = self._containerize_payload_paths(payload)
        timeout_seconds = request.timeout_seconds or get_settings().session_executor_timeout_seconds
        command = self._docker_command(timeout_seconds=timeout_seconds, mounts=mounts)

        started = time.perf_counter()
        try:
            completed = self._run_command(
                command,
                input=json.dumps(payload),
                capture_output=True,
                text=True,
                timeout=timeout_seconds + 5,
                check=False,
            )
        except FileNotFoundError as exc:
            raise PythonSandboxValidationError("session_executor_docker_unavailable") from exc
        except subprocess.TimeoutExpired as exc:
            raise PythonSandboxValidationError("python_sandbox_timeout") from exc

        runtime_ms = max(1, int((time.perf_counter() - started) * 1000))
        if completed.returncode != 0:
            stderr = (completed.stderr or "").strip()
            raise PythonSandboxValidationError(
                f"session_executor_docker_failed:{stderr or 'non_zero_exit'}"
            )
        try:
            parsed = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise PythonSandboxValidationError("python_sandbox_invalid_result") from exc
        if not isinstance(parsed, dict):
            raise PythonSandboxValidationError("python_sandbox_invalid_payload")

        return {
            "ok": bool(parsed.get("ok", False)),
            "stdout": parsed.get("stdout"),
            "stderr": parsed.get("stderr"),
            "error": parsed.get("runtime_error"),
            "plot_url": parsed.get("plot_url"),
            "artifacts": parsed.get("artifacts") if isinstance(parsed.get("artifacts"), list) else [],
            "runtime_ms": runtime_ms,
            "failed_segment_index": parsed.get("failed_segment_index"),
            "limit_errors": parsed.get("limit_errors") if isinstance(parsed.get("limit_errors"), dict) else {},
            "runtime_backend": self.runtime_backend,
        }

    def run_shell(self, request: ShellExecutionRequest) -> dict[str, Any]:
        command_text = request.command.strip() if isinstance(request.command, str) else ""
        if (
            not command_text
            or "\x00" in command_text
            or len(command_text) > SHELL_MAX_COMMAND_CHARS
        ):
            raise ShellExecutionError("shell_command_invalid")
        timeout_seconds = (
            request.timeout_seconds
            if request.timeout_seconds is not None
            else get_settings().session_executor_timeout_seconds
        )
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, int)
            or not 1 <= timeout_seconds <= SHELL_MAX_TIMEOUT_SECONDS
        ):
            raise ShellExecutionError("shell_timeout_invalid")
        payload = {
            "command": command_text,
            "cwd": "/work",
            "timeout_seconds": timeout_seconds,
            "stdout_limit_bytes": SHELL_STDOUT_LIMIT_BYTES,
            "stderr_limit_bytes": SHELL_STDERR_LIMIT_BYTES,
            "max_generated_files": SHELL_MAX_GENERATED_FILES,
            "max_generated_file_bytes": SHELL_MAX_GENERATED_FILE_BYTES,
            "max_generated_total_bytes": SHELL_MAX_GENERATED_TOTAL_BYTES,
            "max_path_bytes": SHELL_MAX_PATH_BYTES,
            "max_output_directories": SHELL_MAX_OUTPUT_DIRECTORIES,
            "max_output_depth": SHELL_MAX_OUTPUT_DEPTH,
            "max_output_entries": SHELL_MAX_OUTPUT_ENTRIES,
        }
        host_uid = os.geteuid()
        host_gid = os.getegid()
        if host_uid <= 0 or host_gid < 0:
            raise ShellExecutionError("shell_executor_host_identity_invalid")
        started = time.perf_counter()
        with tempfile.TemporaryDirectory(prefix="aiw-shell-snapshot-") as temp_directory:
            snapshot_root = Path(temp_directory)
            self._materialize_shell_snapshot(snapshot_root, request.workspace_files)
            cidfile_path = snapshot_root.parent / f"{snapshot_root.name}.cid"
            docker_command = self._docker_shell_command(
                snapshot_root,
                cidfile_path=cidfile_path,
                host_uid=host_uid,
                host_gid=host_gid,
            )
            completed = None
            timed_out = False
            try:
                completed = self._run_command(
                    docker_command,
                    input=json.dumps(payload),
                    capture_output=True,
                    text=True,
                    timeout=timeout_seconds + 5,
                    check=False,
                )
            except FileNotFoundError as exc:
                raise ShellExecutionError("shell_executor_docker_unavailable") from exc
            except subprocess.TimeoutExpired:
                timed_out = True
            finally:
                cleanup_ok = self._cleanup_shell_container(cidfile_path)
                self._make_snapshot_writable(snapshot_root)
                cidfile_path.unlink(missing_ok=True)

            if timed_out:
                if not cleanup_ok:
                    raise ShellExecutionError("shell_executor_cleanup_failed")
                raise ShellExecutionError("shell_executor_timeout")
            if completed is None:
                raise ShellExecutionError("shell_executor_docker_failed")

        runtime_ms = max(1, int((time.perf_counter() - started) * 1000))
        if completed.returncode != 0:
            raise ShellExecutionError("shell_executor_docker_failed")
        try:
            parsed = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise ShellExecutionError("shell_executor_invalid_result") from exc
        return self._validated_shell_result(parsed, runtime_ms=runtime_ms)

    def _materialize_shell_snapshot(
        self,
        root: Path,
        files: tuple[ShellWorkspaceFile, ...],
    ) -> None:
        if len(files) > SHELL_MAX_WORKSPACE_FILES:
            raise ShellExecutionError("shell_workspace_file_count_exceeded")
        normalized_files: list[tuple[str, ShellWorkspaceFile]] = []
        seen_paths: set[str] = set()
        total_size = 0
        for workspace_file in sorted(files, key=lambda item: item.path):
            path = self._safe_shell_path(workspace_file.path, error_code="shell_workspace_path_invalid")
            if any(
                path == existing
                or path.startswith(f"{existing}/")
                or existing.startswith(f"{path}/")
                for existing in seen_paths
            ):
                raise ShellExecutionError("shell_workspace_path_conflict")
            seen_paths.add(path)
            if not isinstance(workspace_file.content, bytes):
                raise ShellExecutionError("shell_workspace_content_invalid")
            if len(workspace_file.content) > SHELL_MAX_WORKSPACE_FILE_BYTES:
                raise ShellExecutionError("shell_workspace_file_size_exceeded")
            total_size += len(workspace_file.content)
            if total_size > SHELL_MAX_WORKSPACE_TOTAL_BYTES:
                raise ShellExecutionError("shell_workspace_total_size_exceeded")
            normalized_files.append((path, workspace_file))
        for path, workspace_file in normalized_files:
            target = root.joinpath(*PurePosixPath(path).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(workspace_file.content)
            target.chmod(0o400)
        for directory in sorted(
            (path for path in root.rglob("*") if path.is_dir()),
            key=lambda path: len(path.parts),
            reverse=True,
        ):
            directory.chmod(0o500)
        root.chmod(0o500)

    @staticmethod
    def _make_snapshot_writable(root: Path) -> None:
        if not root.exists():
            return
        root.chmod(0o700)
        for path in root.rglob("*"):
            if path.is_dir():
                path.chmod(0o700)
            elif path.is_file():
                path.chmod(0o600)

    def _cleanup_shell_container(self, cidfile_path: Path) -> bool:
        if not cidfile_path.exists():
            return True
        try:
            container_id = cidfile_path.read_text(encoding="utf-8").strip()
        except OSError:
            return False
        if not _DOCKER_CONTAINER_ID_RE.fullmatch(container_id):
            return False
        try:
            completed = self._run_command(
                [self._docker_binary, "rm", "-f", container_id],
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return False
        # A successful `docker run --rm` removes the container before cleanup.
        # Docker then returns non-zero here; that is also a clean terminal state.
        return completed.returncode == 0 or "No such container" in (
            completed.stderr or ""
        )

    @staticmethod
    def _safe_shell_path(raw_path: str, *, error_code: str) -> str:
        if not isinstance(raw_path, str):
            raise ShellExecutionError(error_code)
        path = raw_path.strip()
        parts = path.split("/")
        if (
            not path
            or "\x00" in path
            or "\\" in path
            or path.startswith("/")
            or any(part in {"", ".", ".."} for part in parts)
            or len(path.encode("utf-8")) > SHELL_MAX_PATH_BYTES
        ):
            raise ShellExecutionError(error_code)
        return "/".join(PurePosixPath(path).parts)

    @staticmethod
    def _bounded_shell_text(value: Any, *, limit: int) -> tuple[str, bool]:
        if not isinstance(value, str):
            raise ShellExecutionError("shell_executor_invalid_result")
        encoded = value.encode("utf-8")
        if len(encoded) <= limit:
            return value, False
        return encoded[:limit].decode("utf-8", errors="ignore"), True

    def _validated_shell_result(self, raw: Any, *, runtime_ms: int) -> dict[str, Any]:
        if not isinstance(raw, dict) or not isinstance(raw.get("ok"), bool):
            raise ShellExecutionError("shell_executor_invalid_result")
        stdout, stdout_capped = self._bounded_shell_text(
            raw.get("stdout"),
            limit=SHELL_STDOUT_LIMIT_BYTES,
        )
        stderr, stderr_capped = self._bounded_shell_text(
            raw.get("stderr"),
            limit=SHELL_STDERR_LIMIT_BYTES,
        )
        stdout_truncated = raw.get("stdout_truncated")
        stderr_truncated = raw.get("stderr_truncated")
        if not isinstance(stdout_truncated, bool) or not isinstance(stderr_truncated, bool):
            raise ShellExecutionError("shell_executor_invalid_result")
        generated = raw.get("generated_files")
        if not isinstance(generated, list):
            raise ShellExecutionError("shell_executor_invalid_result")
        if len(generated) > SHELL_MAX_GENERATED_FILES:
            raise ShellExecutionError("shell_output_file_count_exceeded")
        raw_error = raw.get("error")
        allowed_errors = {
            None,
            "shell_non_zero_exit",
            "shell_output_depth_exceeded",
            "shell_output_directory_count_exceeded",
            "shell_output_entry_count_exceeded",
            "shell_output_file_count_exceeded",
            "shell_output_file_size_exceeded",
            "shell_output_path_invalid",
            "shell_output_scan_timeout",
            "shell_output_total_size_exceeded",
            "shell_timeout",
        }
        if raw_error not in allowed_errors:
            raise ShellExecutionError("shell_executor_invalid_result")
        if raw["ok"] != (raw_error is None) or (raw_error is not None and generated):
            raise ShellExecutionError("shell_executor_invalid_result")
        exit_code = raw.get("exit_code")
        if isinstance(exit_code, bool) or not isinstance(exit_code, int):
            raise ShellExecutionError("shell_executor_invalid_result")
        if raw["ok"] and exit_code != 0:
            raise ShellExecutionError("shell_executor_invalid_result")
        generated_files: list[dict[str, Any]] = []
        seen_paths: set[str] = set()
        total_size = 0
        for item in generated:
            if not isinstance(item, dict):
                raise ShellExecutionError("shell_executor_invalid_result")
            path = self._safe_shell_path(
                item.get("path"),
                error_code="shell_output_path_invalid",
            )
            if path in seen_paths:
                raise ShellExecutionError("shell_output_path_invalid")
            seen_paths.add(path)
            encoded_content = item.get("content_base64")
            if not isinstance(encoded_content, str):
                raise ShellExecutionError("shell_executor_invalid_result")
            try:
                content = base64.b64decode(encoded_content, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise ShellExecutionError("shell_executor_invalid_result") from exc
            if len(content) > SHELL_MAX_GENERATED_FILE_BYTES:
                raise ShellExecutionError("shell_output_file_size_exceeded")
            total_size += len(content)
            if total_size > SHELL_MAX_GENERATED_TOTAL_BYTES:
                raise ShellExecutionError("shell_output_total_size_exceeded")
            if item.get("size_bytes") != len(content):
                raise ShellExecutionError("shell_executor_invalid_result")
            content_hash = hashlib.sha256(content).hexdigest()
            if item.get("sha256") != content_hash:
                raise ShellExecutionError("shell_executor_invalid_result")
            generated_files.append(
                {
                    "path": path,
                    "content_base64": encoded_content,
                    "size_bytes": len(content),
                    "sha256": content_hash,
                }
            )
        if raw_error in {
            "shell_output_depth_exceeded",
            "shell_output_directory_count_exceeded",
            "shell_output_entry_count_exceeded",
            "shell_output_file_count_exceeded",
            "shell_output_file_size_exceeded",
            "shell_output_total_size_exceeded",
            "shell_output_path_invalid",
            "shell_output_scan_timeout",
        }:
            raise ShellExecutionError(raw_error)
        return {
            "ok": raw["ok"],
            "exit_code": exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "stdout_truncated": stdout_truncated or stdout_capped,
            "stderr_truncated": stderr_truncated or stderr_capped,
            "generated_files": generated_files,
            "error": raw_error,
            "runtime_ms": runtime_ms,
            "runtime_backend": self.runtime_backend,
        }

    def _payload(self, request: PythonExecutionRequest) -> dict[str, Any]:
        if len(request.segments) > MAX_SEGMENTS:
            raise PythonSandboxValidationError("notebook_too_large")
        if sum(len(segment) for segment in request.segments) > MAX_COMBINED_SOURCE_CHARS:
            raise PythonSandboxValidationError("notebook_too_large")
        for segment in request.segments:
            validate_python_code(segment)
        dataset_path = resolve_dataset_path(
            template_id=request.template_id,
            round_id=request.round_id,
            dataset_id=request.dataset_id,
        )
        return {
            "segments": request.segments,
            "dataset_path": str(dataset_path) if dataset_path else None,
            "dataset_paths": dict(request.dataset_paths),
            "memory_limit_bytes": request.memory_limit_bytes,
            "cpu_limit_seconds": request.timeout_seconds or get_settings().session_executor_timeout_seconds,
            "allowed_import_roots": sorted(ALLOWED_IMPORT_ROOTS),
        }

    def _containerize_payload_paths(self, payload: dict[str, Any]) -> tuple[dict[str, Any], list[tuple[Path, str]]]:
        mounts: list[tuple[Path, str]] = []
        parent_to_mount: dict[Path, str] = {}

        def map_path(raw_path: str | None) -> str | None:
            if not raw_path:
                return raw_path
            host_path = Path(raw_path).resolve()
            parent = host_path.parent
            mount = parent_to_mount.get(parent)
            if mount is None:
                mount = f"/workspace/mounts/m{len(parent_to_mount)}"
                parent_to_mount[parent] = mount
                mounts.append((parent, mount))
            return f"{mount}/{host_path.name}"

        mapped = dict(payload)
        mapped["dataset_path"] = map_path(payload.get("dataset_path"))
        mapped["dataset_paths"] = {
            key: mapped_path
            for key, value in dict(payload.get("dataset_paths") or {}).items()
            if (mapped_path := map_path(str(value))) is not None
        }
        return mapped, mounts

    def _docker_command(self, *, timeout_seconds: int, mounts: list[tuple[Path, str]]) -> list[str]:
        settings = get_settings()
        command = [
            self._docker_binary,
            "run",
            "--rm",
            "--network=none",
            "--cpus",
            settings.session_executor_cpu_limit,
            "--memory",
            settings.session_executor_memory_limit,
            "--pids-limit",
            str(settings.session_executor_pids_limit),
            "--read-only",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=64m",
            "--security-opt",
            "no-new-privileges",
            "--cap-drop",
            "ALL",
            "--user",
            "65534:65534",
        ]
        for host_path, container_path in mounts:
            command.extend([
                "--mount",
                f"type=bind,src={host_path},dst={container_path},readonly",
            ])
        command.extend([
            "-i",
            self._image,
            "python",
            "-c",
            _SANDBOX_RUNNER,
        ])
        return command

    def _docker_shell_command(
        self,
        snapshot_root: Path,
        *,
        cidfile_path: Path,
        host_uid: int,
        host_gid: int,
    ) -> list[str]:
        settings = get_settings()
        return [
            self._docker_binary,
            "run",
            "--rm",
            "--cidfile",
            str(cidfile_path),
            "--network=none",
            "--cpus",
            settings.session_executor_cpu_limit,
            "--memory",
            settings.session_executor_memory_limit,
            "--pids-limit",
            str(settings.session_executor_pids_limit),
            "--read-only",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,size=64m",
            "--tmpfs",
            (
                "/work:rw,nosuid,nodev,size=64m,mode=0700,"
                f"uid={host_uid},gid={host_gid}"
            ),
            "--security-opt",
            "no-new-privileges",
            "--cap-drop",
            "ALL",
            "--user",
            f"{host_uid}:{host_gid}",
            "--mount",
            f"type=bind,src={snapshot_root},dst=/workspace,readonly",
            "-i",
            self._image,
            "python",
            "-c",
            _SHELL_RUNNER,
        ]


def get_session_executor() -> SessionExecutor:
    backend = get_settings().session_executor_backend.strip().lower()
    if backend == "disabled":
        return DisabledSessionExecutor()
    if backend == "docker":
        return DockerSessionExecutor()
    if backend == "local_subprocess":
        return LocalSubprocessSessionExecutor()
    raise SessionExecutorError(f"unsupported_session_executor_backend:{backend}")
