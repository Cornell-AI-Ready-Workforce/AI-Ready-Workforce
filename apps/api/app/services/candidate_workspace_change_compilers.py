from __future__ import annotations

from typing import Any

from app.content.formats.plain import block_text as _document_text  # noqa: F401 - pinned by tests
from app.services.candidate_workspace import artifact_path, workspace_service
from app.services.candidate_workspace_change_errors import CandidateWorkspaceChangeCompilerError as CandidateWorkspaceChangeCompilerError
from app.services.staged_outputs import visible_staged_output as _visible_staged_output
from app.services.output_deliverables import staged_html_mode
from app.services.candidate_workspace_write_compiler import compile_write_changeset as compile_write_changeset
from app.services.candidate_workspace_change_compiler_support import (
    MAX_CHANGESET_FILES,
    MAX_EDIT_CHANGES,
    MAX_PATCH_HUNKS_PER_FILE,
    MAX_MUTATION_TOTAL_CONTENT_CHARS,
    MAX_HUNK_TEXT_CHARS,
    CompiledCandidateWorkspaceChangeSet as CompiledCandidateWorkspaceChangeSet,
    _require_keys,
    _without_redundant_common_entry_fields,
    _required_text,
    _common_fields,
    _safe_relative_path,
    _resolve_current_artifact,
    _resolve_current_text_artifact,
    _content_cap,
    _canonical_content as _canonical_content,
    _update_operation as _update_operation,
    _promote_staged_output_operation,
)


def _counted(total: int, chars: int) -> int:
    if total + chars > MAX_MUTATION_TOTAL_CONTENT_CHARS:
        raise CandidateWorkspaceChangeCompilerError("changeset_content_too_large")
    return total + chars


def compile_patch_changeset(
    session_id: str,
    arguments: dict[str, Any],
) -> CompiledCandidateWorkspaceChangeSet:
    summary, rationale, supersede_pending = _common_fields(
        arguments,
        collection_key="files",
    )
    files = arguments.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_CHANGESET_FILES:
        raise CandidateWorkspaceChangeCompilerError("patch_files_invalid")
    artifacts = workspace_service.list_artifacts(session_id)
    operations: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    total_content_chars = 0
    for file_spec in files:
        if not isinstance(file_spec, dict):
            raise CandidateWorkspaceChangeCompilerError("patch_file_invalid")
        file_spec = _without_redundant_common_entry_fields(file_spec)
        _require_keys(
            file_spec,
            required=frozenset({"path"}),
            optional=frozenset(
                {
                    "base_revision_id",
                    "base_content_hash",
                    "hunks",
                    "operations",
                    "staged_output_id",
                    "artifact_type",
                    "title",
                }
            ),
            error_code="patch_file_invalid",
        )
        path = _safe_relative_path(file_spec.get("path"))
        if path in seen_paths:
            raise CandidateWorkspaceChangeCompilerError("duplicate_artifact_path")
        seen_paths.add(path)
        if "staged_output_id" in file_spec:
            if any(
                key in file_spec
                for key in (
                    "base_revision_id",
                    "base_content_hash",
                    "hunks",
                    "operations",
                )
            ):
                raise CandidateWorkspaceChangeCompilerError("patch_file_invalid")
            matches = [artifact for artifact in artifacts if artifact_path(artifact) == path]
            for artifact in matches:
                _resolve_current_artifact(artifacts, path=path, base_revision_id=artifact.get("latest_revision_id"))
            if matches:
                raise CandidateWorkspaceChangeCompilerError("artifact_path_exists")
            staged = _visible_staged_output(
                session_id,
                staged_output_id=file_spec.get("staged_output_id"),
                path=path,
            )
            artifact_type = _required_text(
                file_spec.get("artifact_type", "file"),
                error_code="artifact_type_invalid",
                max_chars=64,
            )
            title = _required_text(
                file_spec.get("title", path.rsplit("/", 1)[-1]),
                error_code="artifact_title_invalid",
                max_chars=255,
            )
            if artifact_type != artifact_type.strip():
                raise CandidateWorkspaceChangeCompilerError("artifact_type_invalid")
            if title != title.strip():
                raise CandidateWorkspaceChangeCompilerError("artifact_title_invalid")
            operation, content_chars = _promote_staged_output_operation(
                staged_output=staged, path=path, artifact_type=artifact_type, title=title,
                mode=staged_html_mode(session_id, path))
            total_content_chars = _counted(total_content_chars, content_chars)
            operations.append(operation)
            continue
        if "base_content_hash" in file_spec or "operations" in file_spec:
            _resolve_current_artifact(artifacts, path=path, base_revision_id=file_spec.get("base_revision_id"))
            raise CandidateWorkspaceChangeCompilerError("patch_file_invalid")
        if (
            "base_revision_id" not in file_spec
            or "hunks" not in file_spec
            or "artifact_type" in file_spec
            or "title" in file_spec
        ):
            raise CandidateWorkspaceChangeCompilerError("patch_file_invalid")
        artifact, before, metadata = _resolve_current_text_artifact(
            artifacts,
            path=path,
            base_revision_id=file_spec.get("base_revision_id"),
        )
        hunks = file_spec.get("hunks")
        if not isinstance(hunks, list) or not 1 <= len(hunks) <= MAX_PATCH_HUNKS_PER_FILE:
            raise CandidateWorkspaceChangeCompilerError("patch_hunks_invalid")
        after = before
        seen_hunks: set[tuple[str, str]] = set()
        for hunk in hunks:
            if not isinstance(hunk, dict):
                raise CandidateWorkspaceChangeCompilerError("patch_hunk_invalid")
            hunk = _without_redundant_common_entry_fields(hunk)
            _require_keys(
                hunk,
                required=frozenset({"old_text", "new_text"}),
                error_code="patch_hunk_invalid",
            )
            old_text = _required_text(
                hunk.get("old_text"),
                error_code="patch_hunk_invalid",
                max_chars=MAX_HUNK_TEXT_CHARS,
            )
            new_text = _required_text(
                hunk.get("new_text"),
                error_code="patch_hunk_invalid",
                max_chars=MAX_HUNK_TEXT_CHARS,
                allow_empty=True,
            )
            if old_text == new_text:
                raise CandidateWorkspaceChangeCompilerError("patch_hunk_no_op")
            identity = (old_text, new_text)
            if identity in seen_hunks:
                raise CandidateWorkspaceChangeCompilerError("duplicate_patch_hunk")
            seen_hunks.add(identity)
            occurrence_count = after.count(old_text)
            if occurrence_count == 0:
                raise CandidateWorkspaceChangeCompilerError("patch_hunk_not_found")
            if occurrence_count != 1:
                raise CandidateWorkspaceChangeCompilerError("patch_hunk_ambiguous")
            after = after.replace(old_text, new_text, 1)
            if len(after) > _content_cap(metadata):
                raise CandidateWorkspaceChangeCompilerError("artifact_content_too_large")
        operations.append(
            _update_operation(
                artifact,
                path=path,
                base_revision_id=str(file_spec["base_revision_id"]),
                before=before,
                after=after,
                metadata=metadata,
                no_op_code="patch_file_no_op",
            )
        )
        total_content_chars = _counted(total_content_chars, len(operations[-1]["operation_payload"]["content"]))
    return CompiledCandidateWorkspaceChangeSet(
        summary=summary,
        rationale=rationale,
        operations=tuple(operations),
        supersede_pending=supersede_pending,
    )


def compile_edit_changeset(
    session_id: str,
    arguments: dict[str, Any],
) -> CompiledCandidateWorkspaceChangeSet:
    summary, rationale, supersede_pending = _common_fields(
        arguments,
        collection_key="changes",
    )
    changes = arguments.get("changes")
    if not isinstance(changes, list) or not 1 <= len(changes) <= MAX_EDIT_CHANGES:
        raise CandidateWorkspaceChangeCompilerError("edit_changes_invalid")
    artifacts = workspace_service.list_artifacts(session_id)
    state_by_path: dict[str, dict[str, Any]] = {}
    seen_changes: set[tuple[str, str, str, str, bool]] = set()
    for change in changes:
        if not isinstance(change, dict):
            raise CandidateWorkspaceChangeCompilerError("edit_change_invalid")
        change = _without_redundant_common_entry_fields(change)
        _require_keys(
            change,
            required=frozenset({"path"}),
            optional=frozenset(
                {
                    "base_revision_id",
                    "base_content_hash",
                    "old_text",
                    "new_text",
                    "replace_all",
                    "operations",
                }
            ),
            error_code="edit_change_invalid",
        )
        path = _safe_relative_path(change.get("path"))
        if "base_content_hash" in change or "operations" in change:
            _resolve_current_artifact(artifacts, path=path, base_revision_id=change.get("base_revision_id"))
            raise CandidateWorkspaceChangeCompilerError("edit_change_invalid")
        _require_keys(
            change,
            required=frozenset(
                {"path", "base_revision_id", "old_text", "new_text"}
            ),
            optional=frozenset({"replace_all"}),
            error_code="edit_change_invalid",
        )
        base_revision_id = change.get("base_revision_id")
        if path not in state_by_path:
            if len(state_by_path) == MAX_CHANGESET_FILES:
                raise CandidateWorkspaceChangeCompilerError("changeset_files_too_many")
            artifact, before, metadata = _resolve_current_text_artifact(
                artifacts,
                path=path,
                base_revision_id=base_revision_id,
            )
            state_by_path[path] = {
                "artifact": artifact,
                "base_revision_id": base_revision_id,
                "before": before,
                "after": before,
                "metadata": metadata,
            }
        state = state_by_path[path]
        if base_revision_id != state["base_revision_id"]:
            raise CandidateWorkspaceChangeCompilerError("stale_base_revision")
        old_text = _required_text(
            change.get("old_text"),
            error_code="edit_change_invalid",
            max_chars=MAX_HUNK_TEXT_CHARS,
        )
        new_text = _required_text(
            change.get("new_text"),
            error_code="edit_change_invalid",
            max_chars=MAX_HUNK_TEXT_CHARS,
            allow_empty=True,
        )
        replace_all = change.get("replace_all", False)
        if not isinstance(replace_all, bool):
            raise CandidateWorkspaceChangeCompilerError("edit_replace_all_invalid")
        if old_text == new_text:
            raise CandidateWorkspaceChangeCompilerError("edit_change_no_op")
        identity = (path, str(base_revision_id), old_text, new_text, replace_all)
        if identity in seen_changes:
            raise CandidateWorkspaceChangeCompilerError("duplicate_edit_change")
        seen_changes.add(identity)
        current = state["after"]
        occurrence_count = current.count(old_text)
        if occurrence_count == 0:
            raise CandidateWorkspaceChangeCompilerError("edit_text_not_found")
        if not replace_all and occurrence_count != 1:
            raise CandidateWorkspaceChangeCompilerError("edit_text_ambiguous")
        state["after"] = current.replace(
            old_text,
            new_text,
            occurrence_count if replace_all else 1,
        )
        if len(str(state["after"])) > _content_cap(state["metadata"]):
            raise CandidateWorkspaceChangeCompilerError("artifact_content_too_large")

    operations: list[dict[str, Any]] = []
    total_content_chars = 0
    for path, state in state_by_path.items():
        operations.append(
            _update_operation(
                state["artifact"],
                path=path,
                base_revision_id=str(state["base_revision_id"]),
                before=state["before"],
                after=state["after"],
                metadata=state["metadata"],
                no_op_code="edit_file_no_op",
            )
        )
        content = operations[-1]["operation_payload"]["content"]
        total_content_chars = _counted(total_content_chars, len(content))
    return CompiledCandidateWorkspaceChangeSet(
        summary=summary,
        rationale=rationale,
        operations=tuple(operations),
        supersede_pending=supersede_pending,
    )
