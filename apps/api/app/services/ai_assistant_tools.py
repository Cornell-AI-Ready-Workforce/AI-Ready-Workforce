from __future__ import annotations

from copy import deepcopy
from fnmatch import fnmatchcase
from typing import Any

from app.services.candidate_workspace_change_compilers import (
    CandidateWorkspaceChangeCompilerError,
    CompiledCandidateWorkspaceChangeSet,
    compile_edit_changeset,
    compile_patch_changeset,
    compile_write_changeset,
)
from app.services.assistant_changeset_errors import changeset_compile_error_result  # noqa: F401 - public name
from app.services.assistant_read_batch import _validate_artifact_pattern, batch_paths, read_batch
from app.services.assistant_read_truncation import (
    AssistantToolError as AssistantToolError,
    _read_range, _truncate_grep_result, _truncate_read_result, resolve_tool_format,
)
from app.content.formats.refusals import CONTRACT_REFUSALS, assistant_write_code
from app.services.candidate_workspace import (
    artifact_path as _artifact_path,
    workspace_service,
)
from app.services.instrument_snapshot import require_instrument_snapshot
from app.repositories.runtime import session_repository
from app.services.session_executor import (
    SHELL_MAX_COMMAND_CHARS,
    ExecutionActor,
    SessionExecutorError,
    ShellExecutionRequest,
    ShellWorkspaceFile,
    get_session_executor,
)
from app.repositories.store import store


class AssistantChangesetCompileError(AssistantToolError):
    def __init__(self, code: str, *, result: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.result = result


ALLOWED_TOOL_NAMES = frozenset(
    {
        "glob",
        "grep",
        "read",
        "read_visible_context",
        "shell",
        "stage_output",
        "log_evidence",
    }
)
ALLOWED_ASSISTANT_EVIDENCE_EVENTS = frozenset(
    {
        "assistant_context_read",
        "assistant_output_staged",
        "assistant_changeset_prepared",
    }
)


def _read_page(result: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    """Validate the read's offset and length, then return that part of the result."""
    window = _read_range(arguments)
    if window is None:
        raise AssistantToolError("read_range_invalid")
    return _truncate_read_result(result, offset=window[0], length=window[1])


def _session_payload(session_id: str) -> dict[str, Any]:
    session = session_repository.get_session(session_id)
    if session is None:
        raise AssistantToolError("session_not_found")
    return {
        **session.model_dump(mode="json"),
        "instrument_snapshot": session.instrument_snapshot,
    }


def _task_prompt(session: dict[str, Any]) -> str:
    instrument = require_instrument_snapshot(
        _dict(session.get("instrument_snapshot"))
    )
    return str(instrument["task_prompt"])


def _dict(value: Any) -> dict[str, Any]:
    return deepcopy(value) if isinstance(value, dict) else {}


def _artifact_summary(artifact: dict[str, Any]) -> dict[str, Any]:
    latest = artifact.get("latest_revision") if isinstance(artifact.get("latest_revision"), dict) else None
    return {
        "artifact_id": artifact["artifact_id"],
        "artifact_type": artifact["artifact_type"],
        "title": artifact["title"],
        "status": artifact["status"],
        "latest_revision_id": artifact.get("latest_revision_id"),
        "latest_revision": (
            {
                "revision_id": latest["revision_id"],
                "revision_number": latest["revision_number"],
                "content_hash": latest["content_hash"],
                "content": deepcopy(latest.get("content")),
                "metadata": deepcopy(latest.get("metadata") or {}),
                "created_by_actor": latest["created_by_actor"],
                "created_from_changeset_id": latest.get("created_from_changeset_id"),
                "created_at": latest["created_at"],
            }
            if latest
            else None
        ),
    }


def _artifact_content_text(artifact: dict[str, Any]) -> str:
    latest = artifact.get("latest_revision")
    latest = latest if isinstance(latest, dict) else {}
    return resolve_tool_format(artifact, latest).grep_text(latest.get("content"))


def _artifact_read_result(artifact: dict[str, Any]) -> dict[str, Any]:
    latest = artifact.get("latest_revision")
    return {
        "artifact_id": str(artifact["artifact_id"]),
        "artifact_type": str(artifact["artifact_type"]),
        "content": (
            deepcopy(latest.get("content"))
            if isinstance(latest, dict)
            else None
        ),
        "metadata": (
            deepcopy(latest.get("metadata") or {})
            if isinstance(latest, dict)
            else {}
        ),
        "path": _artifact_path(artifact),
        "revision_id": str(artifact.get("latest_revision_id") or "") or None,
        "status": str(artifact["status"]),
        "title": str(artifact["title"]),
    }


def _unattached(artifact: dict[str, Any], attached: frozenset[str]) -> bool:
    """A source the participant has not attached is hidden from read, grep and shell (L346)."""
    return artifact["status"] == "source" and str(artifact["artifact_id"]) not in attached


def _read_match(
    artifacts: list[dict[str, Any]], attached: frozenset[str], *, artifact_id: str = "", path: str = "",
) -> dict[str, Any]:
    candidates = [
        artifact
        for artifact in artifacts
        if (
            str(artifact.get("artifact_id") or "") == artifact_id
            if artifact_id
            else _artifact_path(artifact) == path
        )
    ]
    if len(candidates) != 1:
        raise AssistantToolError("artifact_not_visible")
    if _unattached(candidates[0], attached):
        raise AssistantToolError(f"source_not_attached:{_artifact_path(candidates[0])}")
    return _artifact_read_result(candidates[0])


class AIAssistantHost:
    def allowed_tool_names(self) -> set[str]:
        return set(ALLOWED_TOOL_NAMES)

    def compile_changeset_tool_call(
        self,
        *,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> CompiledCandidateWorkspaceChangeSet:
        _session_payload(session_id)
        compiler = {
            "patch": compile_patch_changeset,
            "edit": compile_edit_changeset,
            "write": compile_write_changeset,
        }.get(tool_name)
        if compiler is None:
            raise AssistantToolError(f"changeset_compiler_not_allowed:{tool_name}")
        compiler_arguments = deepcopy(arguments)
        if tool_name == "write":
            compiler_arguments.pop("note", None)
        try:
            return compiler(session_id, compiler_arguments)
        except CandidateWorkspaceChangeCompilerError as exc:
            raise AssistantChangesetCompileError(str(exc)) from exc
        except CONTRACT_REFUSALS as exc:
            # A contract refusal in compilation, a stored body's preview included, is one the model answers.
            raise AssistantChangesetCompileError(assistant_write_code(exc)) from exc

    def handle_tool_call(
        self,
        *,
        session_id: str,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        attached_source_ids: frozenset[str] | None = None,
    ) -> dict[str, Any]:
        """Run one tool. Read, grep and shell need attached_source_ids and skip every source not in the set."""
        if tool_name not in ALLOWED_TOOL_NAMES:
            raise AssistantToolError(f"tool_not_allowed:{tool_name}")
        payload = _dict(arguments or {})
        if tool_name == "glob":
            return self._glob(session_id, payload)
        if tool_name == "read_visible_context":
            return self._read_visible_context(session_id)
        if tool_name == "stage_output":
            return self._stage_output(session_id, payload)
        if tool_name == "log_evidence":
            return self._log_evidence(session_id, payload)
        if attached_source_ids is None:
            # Read, grep and shell fail closed: without the attached set they could read every source (L346).
            raise AssistantToolError("attached_source_ids_required")
        if tool_name == "grep":
            return _truncate_grep_result(self._grep(session_id, payload, attached_source_ids))
        if tool_name == "read":
            return self._read(session_id, payload, attached_source_ids)
        if tool_name == "shell":
            return self._shell(session_id, payload, attached_source_ids)
        raise AssistantToolError(f"tool_not_allowed:{tool_name}")

    def _visible_artifacts(self, session_id: str) -> list[dict[str, Any]]:
        _session_payload(session_id)
        return workspace_service.list_artifacts(session_id)

    def _readable_artifacts(self, session_id: str, attached: frozenset[str]) -> list[dict[str, Any]]:
        return [artifact for artifact in self._visible_artifacts(session_id) if not _unattached(artifact, attached)]

    def _record_context_read(
        self,
        session_id: str,
        *,
        tool: str,
        result_count: int,
    ) -> None:
        session_repository.append_events(
            session_id,
            [
                {
                    "event_type": "assistant_context_read",
                    "payload": {
                        "actor_type": "assistant",
                        "tool": tool,
                        "result_count": result_count,
                    },
                }
            ],
            producer="assistant_tools",
        )

    def _glob(self, session_id: str, arguments: dict[str, Any]) -> dict[str, Any]:
        pattern = _validate_artifact_pattern(
            arguments.get("pattern"),
            field_name="glob_pattern",
        )
        matches = [
            {
                "artifact_id": str(artifact["artifact_id"]),
                "artifact_type": str(artifact["artifact_type"]),
                "path": _artifact_path(artifact),
                "status": str(artifact["status"]),
                "title": str(artifact["title"]),
            }
            for artifact in self._visible_artifacts(session_id)
            if fnmatchcase(_artifact_path(artifact), pattern)
        ]
        matches.sort(key=lambda item: (item["path"], item["artifact_id"]))
        self._record_context_read(
            session_id,
            tool="glob",
            result_count=len(matches),
        )
        return {"matches": matches}

    def _read(self, session_id: str, arguments: dict[str, Any], attached: frozenset[str]) -> dict[str, Any]:
        if "paths" in arguments:
            paths = batch_paths(arguments)
            artifacts = self._visible_artifacts(session_id)
            result = read_batch(paths, lambda path: _read_match(artifacts, attached, path=path))
            count = sum("artifact_id" in entry for entry in result["files"])
            self._record_context_read(session_id, tool="read", result_count=count)
            return result
        artifact_id = str(arguments.get("artifact_id") or "").strip()
        raw_path = arguments.get("path")
        path = (
            _validate_artifact_pattern(raw_path, field_name="artifact_selector")
            if raw_path is not None
            else ""
        )
        if bool(artifact_id) == bool(path):
            raise AssistantToolError("artifact_selector_invalid")
        window = _read_range(arguments)
        if window is None:
            raise AssistantToolError("read_range_invalid")
        artifacts = self._visible_artifacts(session_id)
        result = _truncate_read_result(
            _read_match(artifacts, attached, artifact_id=artifact_id, path=path), offset=window[0], length=window[1],
        )
        self._record_context_read(session_id, tool="read", result_count=1)
        return result

    def _grep(self, session_id: str, arguments: dict[str, Any], attached: frozenset[str]) -> dict[str, Any]:
        query = str(arguments.get("query") or "")
        if not query.strip() or len(query) > 512:
            raise AssistantToolError("grep_query_invalid")
        raw_path_pattern = arguments.get("path_pattern")
        path_pattern = (
            _validate_artifact_pattern(raw_path_pattern, field_name="grep_path_pattern")
            if raw_path_pattern is not None
            else None
        )
        case_sensitive = bool(arguments.get("case_sensitive", False))
        raw_limit = arguments.get("max_results", 50)
        if isinstance(raw_limit, bool) or not isinstance(raw_limit, int) or not 1 <= raw_limit <= 100:
            raise AssistantToolError("grep_max_results_invalid")
        needle = query if case_sensitive else query.casefold()
        matches: list[dict[str, Any]] = []
        for artifact in sorted(
            self._readable_artifacts(session_id, attached),
            key=lambda item: (_artifact_path(item), str(item.get("artifact_id") or "")),
        ):
            path = _artifact_path(artifact)
            if path_pattern is not None and not fnmatchcase(path, path_pattern):
                continue
            for line_number, line in enumerate(_artifact_content_text(artifact).splitlines(), start=1):
                haystack = line if case_sensitive else line.casefold()
                if needle not in haystack:
                    continue
                matches.append(
                    {
                        "artifact_id": str(artifact["artifact_id"]),
                        "line": line[:500],
                        "line_number": line_number,
                        "path": path,
                    }
                )
                if len(matches) == raw_limit:
                    break
            if len(matches) == raw_limit:
                break
        self._record_context_read(
            session_id,
            tool="grep",
            result_count=len(matches),
        )
        return {"matches": matches}

    def _read_visible_context(self, session_id: str) -> dict[str, Any]:
        session = _session_payload(session_id)
        artifacts = [_artifact_summary(item) for item in workspace_service.list_artifacts(session_id)]
        pending = store.candidate_workspace_change_sets.values_where(session_id=str(session_id), status="pending")
        active_changeset = (
            sorted(pending, key=lambda item: str(item.get("created_at", "")))[-1]
            if pending else None
        )
        session_repository.append_events(
            session_id,
            [
                {
                    "event_type": "assistant_context_read",
                    "payload": {
                        "actor_type": "assistant",
                        "artifact_count": len(artifacts),
                        "active_changeset_id": active_changeset["changeset_id"] if active_changeset else None,
                    },
                }
            ], producer="assistant_tools",
        )
        return {
            "session": {
                "session_id": session_id,
                **({} if _dict(session.get("instrument_snapshot")).get("assistant_persona") == "generic_v3"
                   else {"candidate_id": session.get("candidate_id"),
                         "task_prompt": _task_prompt(session),
                         "assistant_mode": _dict(session.get("policy")).get("assistant_mode")}),
                "status": session.get("status"),
            },
            "artifacts": artifacts,
            "active_changeset": deepcopy(active_changeset),
        }

    def _stage_output(self, session_id: str, arguments: dict[str, Any]) -> dict[str, Any]:
        _session_payload(session_id)
        output_type = str(arguments.get("output_type") or "").strip()
        if not output_type:
            raise AssistantToolError("output_type_required")
        if "content" not in arguments:
            raise AssistantToolError("content_required")
        staged = workspace_service.create_staged_output(
            session_id=session_id,
            output_type=output_type,
            content=deepcopy(arguments["content"]),
            created_by_actor="assistant",
            metadata=_dict(arguments.get("metadata")),
        )
        session_repository.append_events(
            session_id,
            [
                {
                    "event_type": "assistant_output_staged",
                    "payload": {
                        "actor_type": "assistant",
                        "staged_output_id": staged["staged_output_id"],
                        "output_type": staged["output_type"],
                    },
                }
            ], producer="assistant_tools",
        )
        return staged

    def _shell(self, session_id: str, arguments: dict[str, Any], attached: frozenset[str]) -> dict[str, Any]:
        _session_payload(session_id)
        command = arguments.get("command")
        if (
            not isinstance(command, str)
            or not command.strip()
            or "\x00" in command
            or len(command.strip()) > SHELL_MAX_COMMAND_CHARS
        ):
            raise AssistantToolError("shell_command_invalid")
        try:
            executor = get_session_executor()
        except SessionExecutorError as exc:
            raise AssistantToolError(str(exc)) from exc
        if executor.runtime_backend != "docker":
            raise AssistantToolError("shell_executor_docker_required")

        artifacts = sorted(
            self._readable_artifacts(session_id, attached),
            key=lambda item: (_artifact_path(item), str(item.get("artifact_id") or "")),
        )
        workspace_files = tuple(
            ShellWorkspaceFile(
                path=_artifact_path(artifact),
                content=_artifact_content_text(artifact).encode("utf-8"),
            )
            for artifact in artifacts
        )
        self._record_context_read(
            session_id,
            tool="shell",
            result_count=len(workspace_files),
        )
        try:
            result = executor.run_shell(
                ShellExecutionRequest(
                    session_id=session_id,
                    actor=ExecutionActor(
                        actor_type="ai_assistant",
                        actor_id="ai_assistant",
                    ),
                    command=command,
                    workspace_files=workspace_files,
                )
            )
        except SessionExecutorError as exc:
            raise AssistantToolError(str(exc)) from exc

        generated_files = result.get("generated_files")
        if not isinstance(generated_files, list):
            raise AssistantToolError("shell_executor_invalid_result")
        return {
            "ok": result.get("ok"),
            "exit_code": result.get("exit_code"),
            "stdout": result.get("stdout"),
            "stderr": result.get("stderr"),
            "stdout_truncated": result.get("stdout_truncated"),
            "stderr_truncated": result.get("stderr_truncated"),
            "error": result.get("error"),
            "runtime_ms": result.get("runtime_ms"),
            "runtime_backend": result.get("runtime_backend"),
            "generated_file_count": len(generated_files),
            "generated_files": deepcopy(generated_files),
        }


    def _log_evidence(self, session_id: str, arguments: dict[str, Any]) -> dict[str, int]:
        _session_payload(session_id)
        event_type = str(arguments.get("event_type") or "").strip()
        if event_type not in ALLOWED_ASSISTANT_EVIDENCE_EVENTS:
            raise AssistantToolError(f"event_type_not_allowed:{event_type}")
        payload = _dict(arguments.get("payload"))
        payload["actor_type"] = "assistant"
        session_repository.append_events(session_id, [{"event_type": event_type, "payload": payload}], producer="assistant_tools")
        return {"accepted": 1}

ai_assistant_host = AIAssistantHost()
