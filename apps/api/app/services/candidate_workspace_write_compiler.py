from __future__ import annotations

from collections import Counter
from typing import Any

from app.content.output_html_repair import repair_counts
from app.content.formats import resolve_format
from app.services.candidate_workspace import artifact_path, workspace_service
from app.services.candidate_workspace_change_errors import CandidateWorkspaceChangeCompilerError
from app.services.candidate_workspace_change_content import canonical_inline_write
from app.services.output_deliverables import new_html_file, staged_html_mode
from app.services.staged_outputs import visible_staged_output as _visible_staged_output
from app.services.candidate_workspace_change_compiler_support import (
    MAX_CHANGESET_FILES,
    MAX_MUTATION_CONTENT_CHARS,
    CompiledCandidateWorkspaceChangeSet,
    _require_keys,
    _without_redundant_common_entry_fields,
    _required_text,
    _common_fields,
    _safe_relative_path,
    _resolve_current_text_artifact,
    _update_operation,
    _create_operation,
    _promote_staged_output_operation,
)






def compile_write_changeset(
    session_id: str,
    arguments: dict[str, Any],
) -> CompiledCandidateWorkspaceChangeSet:
    # Import after module initialization to avoid a cycle and retain the shared size-limit test seam.
    from app.services.candidate_workspace_change_compilers import _counted

    top_level_revision = arguments.get("base_revision_id")
    if "base_revision_id" in arguments:
        if not isinstance(top_level_revision, str) or not top_level_revision:
            raise CandidateWorkspaceChangeCompilerError("base_revision_id_invalid")
        arguments = {key: value for key, value in arguments.items() if key != "base_revision_id"}

    summary, rationale, supersede_pending = _common_fields(
        arguments,
        collection_key="files",
    )
    files = arguments.get("files")
    if not isinstance(files, list) or not 1 <= len(files) <= MAX_CHANGESET_FILES:
        raise CandidateWorkspaceChangeCompilerError("write_files_invalid")
    artifacts = workspace_service.list_artifacts(session_id)
    operations: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    total_content_chars = 0
    repairs: Counter[str] = Counter()
    for file_spec in files:
        if not isinstance(file_spec, dict):
            raise CandidateWorkspaceChangeCompilerError("write_file_invalid")
        file_spec = _without_redundant_common_entry_fields(file_spec)
        _require_keys(
            file_spec,
            required=frozenset({"path"}),
            optional=frozenset(
                {
                    "content",
                    "staged_output_id",
                    "base_revision_id",
                    "artifact_type",
                    "title",
                }
            ),
            error_code="write_file_invalid",
        )
        if (
            top_level_revision is not None
            and file_spec.get("base_revision_id", top_level_revision) != top_level_revision
        ):
            raise CandidateWorkspaceChangeCompilerError("changeset_arguments_invalid")
        has_inline_content = "content" in file_spec
        has_staged_output = "staged_output_id" in file_spec
        if has_staged_output and has_inline_content:
            raise CandidateWorkspaceChangeCompilerError("write_file_source_invalid")
        if not has_inline_content and not has_staged_output:
            raise CandidateWorkspaceChangeCompilerError("write_file_source_invalid")
        path = _safe_relative_path(file_spec.get("path"))
        if path in seen_paths:
            raise CandidateWorkspaceChangeCompilerError("duplicate_artifact_path")
        seen_paths.add(path)
        matches = [artifact for artifact in artifacts if artifact_path(artifact) == path]
        for match in matches:
            latest = match.get("latest_revision")
            if isinstance(latest, dict) and resolve_format(match, latest).format_id == "document_v1":
                raise CandidateWorkspaceChangeCompilerError("format_retired")
        if has_staged_output:
            if "base_revision_id" in file_spec:
                raise CandidateWorkspaceChangeCompilerError(
                    "staged_output_base_revision_forbidden"
                )
            if matches:
                raise CandidateWorkspaceChangeCompilerError("artifact_path_exists")
            staged = _visible_staged_output(
                session_id,
                staged_output_id=file_spec.get("staged_output_id"),
                path=path,
            )
            raw_artifact_type = file_spec.get("artifact_type", "file")
            artifact_type = _required_text(
                raw_artifact_type.strip() if isinstance(raw_artifact_type, str) else raw_artifact_type,
                error_code="artifact_type_invalid",
                max_chars=64,
            )
            raw_title = file_spec.get("title", path.rsplit("/", 1)[-1])
            title = _required_text(
                raw_title.strip() if isinstance(raw_title, str) else raw_title,
                error_code="artifact_title_invalid",
                max_chars=255,
            )
            operation, content_chars = _promote_staged_output_operation(
                staged_output=staged, path=path, artifact_type=artifact_type, title=title,
                mode=staged_html_mode(session_id, path))
            total_content_chars = _counted(total_content_chars, content_chars)
            operations.append(operation)
            continue
        content_mode, raw_content = (None, file_spec["content"]) if matches else new_html_file(
            session_id, path, file_spec["content"])
        write_metadata = {"content_mode": content_mode}
        if len(matches) == 1:
            existing_revision = matches[0].get("latest_revision")
            if isinstance(existing_revision, dict):
                write_metadata = existing_revision.get("metadata") or {}
        raw_content, counts = canonical_inline_write(raw_content, write_metadata)
        repairs.update({entry["rule"]: entry["count"] for entry in counts})
        content = _required_text(
            raw_content,
            error_code="write_content_invalid",
            max_chars=MAX_MUTATION_CONTENT_CHARS,
            allow_empty=True,
        )
        total_content_chars = _counted(total_content_chars, len(content))
        if len(matches) > 1:
            raise CandidateWorkspaceChangeCompilerError("artifact_path_ambiguous")
        if matches:
            base_revision_id = file_spec.get(
                "base_revision_id",
                top_level_revision or matches[0].get("latest_revision_id"),
            )
            artifact, before, metadata = _resolve_current_text_artifact(
                artifacts,
                path=path,
                base_revision_id=base_revision_id,
            )
            if "artifact_type" in file_spec and file_spec["artifact_type"] != artifact["artifact_type"]:
                raise CandidateWorkspaceChangeCompilerError("existing_artifact_type_mismatch")
            operations.append(
                _update_operation(
                    artifact,
                    path=path,
                    base_revision_id=str(base_revision_id),
                    before=before,
                    after=content,
                    metadata=metadata,
                    no_op_code="write_file_no_op",
                )
            )
            continue
        if "base_revision_id" in file_spec:
            raise CandidateWorkspaceChangeCompilerError("new_artifact_base_revision_forbidden")
        raw_artifact_type = file_spec.get("artifact_type", "html" if content_mode else "text")
        artifact_type = _required_text(
            raw_artifact_type.strip() if isinstance(raw_artifact_type, str) else raw_artifact_type,
            error_code="artifact_type_invalid",
            max_chars=64,
        )
        if content_mode and artifact_type != "html":
            raise CandidateWorkspaceChangeCompilerError(f"{content_mode.split('_')[0]}_artifact_type")
        raw_title = file_spec.get("title", path.rsplit("/", 1)[-1])
        title = _required_text(
            raw_title.strip() if isinstance(raw_title, str) else raw_title,
            error_code="artifact_title_invalid",
            max_chars=255,
        )
        operations.append(
            _create_operation(
                path=path,
                content=content,
                artifact_type=artifact_type,
                title=title,
                content_mode=content_mode,
            )
        )
    return CompiledCandidateWorkspaceChangeSet(
        summary=summary,
        rationale=rationale,
        operations=tuple(operations),
        supersede_pending=supersede_pending,
        repairs=tuple(repair_counts(repairs)),
    )
