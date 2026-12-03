from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import load_only

from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.formats import FormatError, canonical_write, format_spec, resolve_format
from app.content.formats.refusals import assistant_write_code
from app.content.file_extensions import KNOWN_FILE_EXTENSIONS
from app.models.workspace import (
    CandidateWorkspaceArtifactModel,
    CandidateWorkspaceArtifactRevisionModel,
)
from app.content.candidate_workspace_identity import (
    workspace_artifact_path,
)
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceApplyError


def _canonical_workspace_write(content: Any, metadata: dict[str, Any] | None) -> Any:
    try:
        return canonical_write(content, metadata)[0]
    except (DeckHTMLValidationError, FormatError) as exc:
        raise CandidateWorkspaceApplyError(assistant_write_code(exc)) from exc


def _revision_format(artifact_type: object, title: object, content: Any, metadata: dict[str, Any] | None) -> str:
    """The durable format of a revision row about to be written."""
    return resolve_format({"artifact_type": artifact_type, "title": title},
                          {"content": content, "metadata": metadata}).format_id


def _locked_artifact_revisions(db, tenant_id, session_id):
    artifact = CandidateWorkspaceArtifactModel
    revision = CandidateWorkspaceArtifactRevisionModel
    artifacts = db.scalars(select(artifact).where(
        artifact.tenant_id == tenant_id, artifact.session_id == session_id,
    ).order_by(artifact.artifact_id).with_for_update()).all()
    if not artifacts:
        return
    # Read the revision pointers after acquiring the artifact locks. Content is needed only on a staged path collision.
    revisions = db.scalars(select(revision).where(
        revision.tenant_id == tenant_id, revision.session_id == session_id,
        revision.revision_id.in_([a.latest_revision_id for a in artifacts]),
    ).options(load_only(revision.revision_id, revision.metadata_json, revision.format)))
    by_id = {row.revision_id: row for row in revisions}
    for row in artifacts:
        yield row, by_id.get(row.latest_revision_id)


def _candidate_workspace_artifact_path(
    artifact: CandidateWorkspaceArtifactModel,
    revision: CandidateWorkspaceArtifactRevisionModel | None,
) -> str:
    metadata = revision.metadata_json if revision is not None else None
    return workspace_artifact_path(
        metadata if isinstance(metadata, dict) else None,
        artifact.title,
    )


_CANDIDATE_DIRECT_EDIT_FORMATS = {
    "csv",
    "html",
    "htm",
    "json",
    "markdown",
    "md",
    "txt",
    "text",
}


def _candidate_workspace_artifact_format(
    artifact: CandidateWorkspaceArtifactModel,
    revision: CandidateWorkspaceArtifactRevisionModel,
) -> str:
    path = _candidate_workspace_artifact_path(artifact, revision)
    name = path.rsplit("/", 1)[-1].strip()
    if "." in name:
        extension = name.rsplit(".", 1)[-1].strip().lower()
        if extension in KNOWN_FILE_EXTENSIONS:
            return extension
    return "text"


# Save's predicates. The API derives format_editable and read_only from the same ones.
CANDIDATE_EDITABLE_ARTIFACT_STATUSES = frozenset({"active", "candidate_owned"})
# Formats whose save shapes come only from the registry; the older formats keep
# today's guards (H23). A format without save shapes is read-only for candidates.
REGISTRY_SAVE_FORMATS = frozenset({"output_html_v1", "source_html_v1"})


def candidate_direct_edit(policy: Any) -> bool:
    return isinstance(policy, dict) and policy.get("direct_edit_capability_version") == "1.0"


def candidate_save_shapes(artifact: Any, revision: Any) -> frozenset[str]:
    """The save bodies the Save guards accept for a revision, by its content and path (title, content, metadata_json)."""
    spec = resolve_format(None,
                          {"content": revision.content, "metadata": revision.metadata_json,
                           "format": getattr(revision, "format", None)})
    if spec.format_id == "document_v1":
        return frozenset()
    mode = (revision.metadata_json or {}).get("content_mode")
    if mode in REGISTRY_SAVE_FORMATS:
        return format_spec(mode).save_shapes
    shapes = set()
    if mode == "deck_html_v1":
        shapes.add("deck_transaction_v1")
    if isinstance(revision.content, str) and (
            _candidate_workspace_artifact_format(artifact, revision) in _CANDIDATE_DIRECT_EDIT_FORMATS):
        shapes.add("content")
    return frozenset(shapes)
