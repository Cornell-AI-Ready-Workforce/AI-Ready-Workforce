from __future__ import annotations

import base64
import binascii
import hashlib
from copy import deepcopy
from uuid import uuid4
from sqlalchemy import select
from app.models.workspace import (
    CandidateWorkspaceArtifactModel,
    CandidateWorkspaceArtifactRevisionModel,
    CandidateWorkspaceStagedOutputModel,
)
from app.content.candidate_workspace_identity import workspace_content_hash
from app.content.formats import resolve_format
from app.repositories.sql_store_domains.workspace_content import (
    _candidate_workspace_artifact_path,
    _canonical_workspace_write,
    _revision_format,
)
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceApplyError


class SQLWorkspaceStagingMixin:
    def _promote_candidate_workspace_staged_output(
        self, db, changeset, payload, metadata, now, reserved_create_paths
    ) -> None:
        staged_output_id = payload.get("staged_output_id")
        if not staged_output_id:
            raise CandidateWorkspaceApplyError("staged_output_required")
        staged = db.execute(
            select(CandidateWorkspaceStagedOutputModel)
            .where(
                CandidateWorkspaceStagedOutputModel.staged_output_id == str(staged_output_id),
                CandidateWorkspaceStagedOutputModel.tenant_id == changeset.tenant_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if staged is None or staged.session_id != changeset.session_id:
            raise CandidateWorkspaceApplyError("staged_output_not_visible")
        if staged.status != "staged":
            raise CandidateWorkspaceApplyError("staged_output_not_staged")
        expected_metadata = payload.get("metadata")
        staged_metadata = staged.metadata_json
        is_shell_file = (isinstance(expected_metadata, dict) and expected_metadata.get("source_tool") == "shell") or (
            isinstance(staged_metadata, dict) and staged_metadata.get("source_tool") == "shell"
        )
        if is_shell_file:
            expected_path = expected_metadata.get("path") if isinstance(expected_metadata, dict) else None
            expected_digest = expected_metadata.get("sha256") if isinstance(expected_metadata, dict) else None
            expected_size = expected_metadata.get("size_bytes") if isinstance(expected_metadata, dict) else None
            staged_content = staged.content
            if (
                not isinstance(expected_metadata, dict)
                or not isinstance(staged_metadata, dict)
                or not isinstance(expected_path, str)
                or not expected_path
                or not isinstance(expected_digest, str)
                or len(expected_digest) != 64
                or any(character not in "0123456789abcdef" for character in expected_digest)
                or isinstance(expected_size, bool)
                or not isinstance(expected_size, int)
                or expected_size < 0
                or expected_metadata.get("source_tool") != "shell"
                or any(
                    expected_metadata.get(key) != staged_metadata.get(key)
                    for key in (
                        "path",
                        "sha256",
                        "size_bytes",
                        "source_tool",
                    )
                )
                or not isinstance(staged_content, dict)
                or set(staged_content) != {"encoding", "data"}
                or staged_content.get("encoding") != "base64"
                or not isinstance(staged_content.get("data"), str)
            ):
                raise CandidateWorkspaceApplyError("staged_output_integrity_changed")
            try:
                decoded = base64.b64decode(
                    staged_content["data"],
                    validate=True,
                )
            except (binascii.Error, ValueError) as exc:
                raise CandidateWorkspaceApplyError("staged_output_integrity_changed") from exc
            if len(decoded) != expected_size or hashlib.sha256(decoded).hexdigest() != expected_digest:
                raise CandidateWorkspaceApplyError("staged_output_integrity_changed")
            if expected_path in reserved_create_paths:
                raise CandidateWorkspaceApplyError("artifact_path_exists")
            existing_artifacts = (
                db.execute(
                    select(CandidateWorkspaceArtifactModel)
                    .where(
                        CandidateWorkspaceArtifactModel.tenant_id == changeset.tenant_id,
                        CandidateWorkspaceArtifactModel.session_id == changeset.session_id,
                    )
                    .with_for_update()
                )
                .scalars()
                .all()
            )
            for existing_artifact in existing_artifacts:
                existing_revision = db.execute(
                    select(CandidateWorkspaceArtifactRevisionModel).where(
                        CandidateWorkspaceArtifactRevisionModel.revision_id == existing_artifact.latest_revision_id,
                        CandidateWorkspaceArtifactRevisionModel.tenant_id == changeset.tenant_id,
                    )
                ).scalar_one_or_none()
                if (
                    _candidate_workspace_artifact_path(
                        existing_artifact,
                        existing_revision,
                    )
                    == expected_path
                ):
                    if existing_revision is not None and resolve_format(None, {
                        "content": existing_revision.content, "metadata": existing_revision.metadata_json,
                        "format": existing_revision.format,
                    }).format_id == "document_v1":
                        raise CandidateWorkspaceApplyError("format_retired")
                    raise CandidateWorkspaceApplyError("artifact_path_exists")
        artifact_id = str(uuid4())
        revision_id = str(uuid4())
        # H30: a shell file promoted as output HTML stores its decoded text, validated again here.
        output = is_shell_file and metadata.get("content_mode") == "output_html_v1"
        content = _canonical_workspace_write(decoded if output else deepcopy(staged.content), metadata)
        artifact_type = str(payload.get("artifact_type") or staged.output_type)
        title = str(payload.get("title") or "Staged output")
        db.add(
            CandidateWorkspaceArtifactModel(
                artifact_id=artifact_id,
                tenant_id=changeset.tenant_id,
                session_id=changeset.session_id,
                artifact_type=artifact_type,
                title=title,
                status="active",
                latest_revision_id=revision_id,
                created_by_actor="assistant",
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            CandidateWorkspaceArtifactRevisionModel(
                revision_id=revision_id,
                tenant_id=changeset.tenant_id,
                session_id=changeset.session_id,
                artifact_id=artifact_id,
                parent_revision_id=None,
                revision_number=1,
                content=content,
                content_hash=workspace_content_hash(content),
                metadata_json=metadata,
                created_by_actor="assistant",
                created_by_subject=None,
                creation_reason="changeset_apply",
                created_from_changeset_id=changeset.changeset_id,
                client_save_id=None,
                content_purged_at=None,
                format=_revision_format(artifact_type, title, content, metadata),
                created_at=now,
            )
        )
        staged.status = "promoted"
        if is_shell_file:
            reserved_create_paths.add(expected_path)
