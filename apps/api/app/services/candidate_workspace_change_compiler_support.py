from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.formats import FormatError, canonical_write, format_spec, resolve_format
from app.content.formats.refusals import assistant_write_code
from app.services.candidate_workspace import (
    READ_ONLY_ARTIFACT_STATUSES,
    artifact_path,
)
from app.services.candidate_workspace_change_errors import CandidateWorkspaceChangeCompilerError
from app.services.staged_outputs import staged_output_bytes


MAX_CHANGESET_FILES = 16
MAX_EDIT_CHANGES = 100
MAX_PATCH_HUNKS_PER_FILE = 50
MAX_MUTATION_CONTENT_CHARS = 200_000
# Two full-size output files (1 MB each, H14) fit one change set.
MAX_MUTATION_TOTAL_CONTENT_CHARS = 2_097_152
MAX_MUTATION_PREVIEW_CHARS = 20_000
MAX_MUTATION_SUMMARY_CHARS = 500
MAX_MUTATION_RATIONALE_CHARS = 2_000
MAX_MUTATION_PATH_CHARS = 256
MAX_HUNK_TEXT_CHARS = 100_000
REDUNDANT_ENTRY_COMMON_FIELDS = frozenset({"summary", "rationale", "supersede_pending"})


@dataclass(frozen=True)
class CompiledCandidateWorkspaceChangeSet:
    summary: str
    rationale: str
    operations: tuple[dict[str, Any], ...]
    supersede_pending: bool
    repairs: tuple[dict, ...] = ()


def _require_keys(
    value: dict[str, Any],
    *,
    required: frozenset[str],
    optional: frozenset[str] = frozenset(),
    error_code: str,
) -> None:
    keys = frozenset(value)
    if not required.issubset(keys) or not keys.issubset(required | optional):
        raise CandidateWorkspaceChangeCompilerError(error_code)


def _without_redundant_common_entry_fields(
    value: dict[str, Any],
) -> dict[str, Any]:
    return {key: item for key, item in value.items() if key not in REDUNDANT_ENTRY_COMMON_FIELDS}


def _required_text(
    value: Any,
    *,
    error_code: str,
    max_chars: int,
    allow_empty: bool = False,
) -> str:
    if not isinstance(value, str):
        raise CandidateWorkspaceChangeCompilerError(error_code)
    if (not allow_empty and not value.strip()) or len(value) > max_chars:
        raise CandidateWorkspaceChangeCompilerError(error_code)
    return value


def _common_fields(
    arguments: dict[str, Any],
    *,
    collection_key: str,
) -> tuple[str, str, bool]:
    _require_keys(
        arguments,
        required=frozenset({"summary", "rationale", collection_key}),
        optional=frozenset({"supersede_pending"}),
        error_code="changeset_arguments_invalid",
    )
    summary = _required_text(
        arguments.get("summary"),
        error_code="summary_invalid",
        max_chars=MAX_MUTATION_SUMMARY_CHARS,
    ).strip()
    rationale = _required_text(
        arguments.get("rationale"),
        error_code="rationale_invalid",
        max_chars=MAX_MUTATION_RATIONALE_CHARS,
    ).strip()
    supersede_pending = arguments.get("supersede_pending", True)
    if not isinstance(supersede_pending, bool):
        raise CandidateWorkspaceChangeCompilerError("supersede_pending_invalid")
    return summary, rationale, supersede_pending


def _safe_relative_path(value: Any) -> str:
    if not isinstance(value, str) or value != value.strip():
        raise CandidateWorkspaceChangeCompilerError("artifact_path_invalid")
    if not value or len(value) > MAX_MUTATION_PATH_CHARS or value.startswith("/"):
        raise CandidateWorkspaceChangeCompilerError("artifact_path_invalid")
    if "\\" in value or ":" in value or "\x00" in value or any(ord(char) < 32 for char in value):
        raise CandidateWorkspaceChangeCompilerError("artifact_path_invalid")
    parts = value.split("/")
    if any(not part or part in {".", ".."} for part in parts):
        raise CandidateWorkspaceChangeCompilerError("artifact_path_invalid")
    if any(character in value for character in "*?[]"):
        raise CandidateWorkspaceChangeCompilerError("artifact_path_invalid")
    return value


def _resolve_current_artifact(
    artifacts: list[dict[str, Any]],
    *,
    path: str,
    base_revision_id: Any,
) -> tuple[dict[str, Any], Any, dict[str, Any]]:
    if not isinstance(base_revision_id, str) or not base_revision_id:
        raise CandidateWorkspaceChangeCompilerError("base_revision_id_invalid")
    matches = [artifact for artifact in artifacts if artifact_path(artifact) == path]
    if not matches:
        raise CandidateWorkspaceChangeCompilerError("artifact_path_not_found")
    if len(matches) != 1:
        raise CandidateWorkspaceChangeCompilerError("artifact_path_ambiguous")
    artifact = matches[0]
    latest = artifact.get("latest_revision")
    if not isinstance(latest, dict) or artifact.get("latest_revision_id") != base_revision_id:
        raise CandidateWorkspaceChangeCompilerError("stale_base_revision")
    if artifact.get("status") in READ_ONLY_ARTIFACT_STATUSES:
        raise CandidateWorkspaceChangeCompilerError("artifact_read_only")
    if resolve_format(artifact, latest).format_id == "document_v1":
        raise CandidateWorkspaceChangeCompilerError("format_retired")
    content = latest.get("content")
    metadata = latest.get("metadata")
    normalized_metadata = deepcopy(metadata) if isinstance(metadata, dict) else {}
    normalized_metadata.setdefault("path", path)
    return artifact, content, normalized_metadata


def _resolve_current_text_artifact(
    artifacts: list[dict[str, Any]],
    *,
    path: str,
    base_revision_id: Any,
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    artifact, content, metadata = _resolve_current_artifact(
        artifacts,
        path=path,
        base_revision_id=base_revision_id,
    )
    if not isinstance(content, str):
        raise CandidateWorkspaceChangeCompilerError("artifact_content_not_text")
    if len(content) > _content_cap(metadata):
        raise CandidateWorkspaceChangeCompilerError("artifact_content_too_large")
    return artifact, content, metadata


def _content_cap(metadata: dict[str, Any]) -> float:
    # An output keeps its own 1 MB guard (output_contract_violation:file_size, H14), so patches reach every output.
    return float("inf") if metadata.get("content_mode") == "output_html_v1" else MAX_MUTATION_CONTENT_CHARS




def _preview(content: str) -> str:
    if len(content) <= MAX_MUTATION_PREVIEW_CHARS:
        return content
    return f"{content[: MAX_MUTATION_PREVIEW_CHARS - 1]}…"




def _canonical_content(content: Any, metadata: dict[str, Any]) -> Any:
    try:
        return canonical_write(content, metadata)[0]
    except (DeckHTMLValidationError, FormatError) as exc:
        raise CandidateWorkspaceChangeCompilerError(assistant_write_code(exc, content)) from exc


def _update_operation(
    artifact: dict[str, Any],
    *,
    path: str,
    base_revision_id: str,
    before: str | dict[str, Any],
    after: str | dict[str, Any],
    metadata: dict[str, Any],
    no_op_code: str,
) -> dict[str, Any]:
    after = _canonical_content(after, metadata)
    if after == before:
        raise CandidateWorkspaceChangeCompilerError(no_op_code)
    preview_text = resolve_format(artifact, {"content": before, "metadata": metadata}).preview_text
    before_text, after_text = preview_text(before), preview_text(after)
    return {
        "operation_type": "update_artifact",
        "target_artifact_id": artifact["artifact_id"],
        "target_artifact_type": artifact["artifact_type"],
        "base_revision_id": base_revision_id,
        "operation_payload": {
            "content": after,
            "metadata": metadata,
        },
        "before_preview": _preview(before_text),
        "after_preview": _preview(after_text),
        "summary": f"Update {path}",
    }


def _create_operation(
    *,
    path: str,
    content: str,
    artifact_type: str,
    title: str,
    content_mode: str | None = None,
) -> dict[str, Any]:
    metadata = {"path": path}
    if content_mode is not None:
        metadata["content_mode"] = content_mode
    content = _canonical_content(content, metadata)
    return {
        "operation_type": "create_artifact",
        "target_artifact_id": None,
        "target_artifact_type": artifact_type,
        "base_revision_id": None,
        "operation_payload": {
            "artifact_type": artifact_type,
            "title": title,
            "content": content,
            "metadata": metadata,
        },
        "before_preview": "",
        "after_preview": _preview(resolve_format({"artifact_type": artifact_type, "title": title},
                                                 {"content": content, "metadata": metadata}).preview_text(content)),
        "summary": f"Create {path}",
    }


def _promote_staged_output_operation(
    *,
    staged_output: dict[str, Any],
    path: str,
    artifact_type: str,
    title: str,
    mode: str | None = None,
) -> tuple[dict[str, Any], int]:
    """The operation and the characters it adds to the change set: an output's canonical body, else none."""
    metadata = deepcopy(staged_output["metadata"])
    after, canonical = f"Generated file: {path} ({metadata['size_bytes']} bytes)", ""
    if mode is not None:  # H30: a new .html shell file in an output session is output HTML.
        if artifact_type not in ("file", "html"):
            raise CandidateWorkspaceChangeCompilerError("output_artifact_type")
        artifact_type, metadata["content_mode"] = "html", mode
        canonical = _canonical_content(staged_output_bytes(staged_output), metadata)
        after = format_spec(mode).preview_text(canonical)
    return {
        "operation_type": "promote_staged_output",
        "target_artifact_id": None,
        "target_artifact_type": artifact_type,
        "base_revision_id": None,
        "operation_payload": {
            "staged_output_id": staged_output["staged_output_id"],
            "artifact_type": artifact_type,
            "title": title,
            "metadata": metadata,
        },
        "before_preview": "",
        "after_preview": _preview(after),
        "summary": f"Add {path}",
    }, len(canonical)
