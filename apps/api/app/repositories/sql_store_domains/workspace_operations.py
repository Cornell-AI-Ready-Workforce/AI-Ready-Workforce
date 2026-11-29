from __future__ import annotations

from copy import deepcopy
from uuid import uuid4

from sqlalchemy import select

from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.output_html_rules import OutputHTMLValidationError
from app.content.formats import resolve_format
from app.core.deck_html import enforce_element_scope
from app.core import output_html_scope
from app.models.workspace import (
    CandidateWorkspaceArtifactModel,
    CandidateWorkspaceArtifactRevisionModel,
    CandidateWorkspaceContextItemModel,
)
from app.content.candidate_workspace_identity import (
    workspace_content_hash,
)
from app.repositories.sql_store_domains.values import _now
from app.repositories.sql_store_domains.workspace_content import (
    _candidate_workspace_artifact_path,
    _canonical_workspace_write,
    _revision_format,
)
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceApplyError


class SQLWorkspaceOperationsMixin:
    def _apply_candidate_workspace_operations(self, db, changeset, request_message_id: str) -> None:
        context_rows = db.execute(select(CandidateWorkspaceContextItemModel).where(
            CandidateWorkspaceContextItemModel.tenant_id == changeset.tenant_id,
            CandidateWorkspaceContextItemModel.session_id == changeset.session_id,
            CandidateWorkspaceContextItemModel.consumed_by_request_message_id == request_message_id,
            CandidateWorkspaceContextItemModel.source_kind == 'artifact_revision',
        )).scalars().all()
        reserved_create_paths: set[str] = set()
        for operation in changeset.operations:
            operation_type = operation.get("operation_type")
            payload = (
                operation.get("operation_payload")
                if isinstance(operation.get("operation_payload"), dict)
                else {}
            )
            metadata = (
                deepcopy(payload.get("metadata"))
                if isinstance(payload.get("metadata"), dict)
                else {}
            )
            now = _now()

            if operation_type == "create_artifact":
                if operation.get("target_artifact_id") or operation.get("base_revision_id"):
                    raise CandidateWorkspaceApplyError("create_artifact_target_invalid")
                artifact_type = payload.get("artifact_type")
                title = payload.get("title")
                content = _canonical_workspace_write(payload.get("content"), metadata)
                path = metadata.get("path")
                if (
                    not isinstance(artifact_type, str)
                    or not artifact_type.strip()
                    or not isinstance(title, str)
                    or not title.strip()
                    or not isinstance(content, str)
                    or not isinstance(path, str)
                    or not path
                ):
                    raise CandidateWorkspaceApplyError("create_artifact_invalid")
                if path in reserved_create_paths:
                    raise CandidateWorkspaceApplyError("artifact_path_exists")
                existing_artifacts = (
                    db.execute(
                        select(CandidateWorkspaceArtifactModel)
                        .where(
                            CandidateWorkspaceArtifactModel.tenant_id
                            == changeset.tenant_id,
                            CandidateWorkspaceArtifactModel.session_id
                            == changeset.session_id,
                        )
                        .with_for_update()
                    )
                    .scalars()
                    .all()
                )
                for existing_artifact in existing_artifacts:
                    existing_revision = db.execute(
                        select(CandidateWorkspaceArtifactRevisionModel).where(
                            CandidateWorkspaceArtifactRevisionModel.revision_id
                            == existing_artifact.latest_revision_id,
                            CandidateWorkspaceArtifactRevisionModel.tenant_id
                            == changeset.tenant_id,
                        )
                    ).scalar_one_or_none()
                    if (
                        _candidate_workspace_artifact_path(
                            existing_artifact,
                            existing_revision,
                        )
                        == path
                    ):
                        raise CandidateWorkspaceApplyError("artifact_path_exists")
                artifact_id = str(uuid4())
                revision_id = str(uuid4())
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
                reserved_create_paths.add(path)
                continue

            if operation_type == "document_patch":
                raise CandidateWorkspaceApplyError("format_retired")

            if operation_type == "update_artifact":
                artifact_id = operation.get("target_artifact_id")
                base_revision_id = operation.get("base_revision_id")
                if not artifact_id or not base_revision_id:
                    raise CandidateWorkspaceApplyError(
                        "operation_missing_artifact_revision"
                    )
                artifact = db.execute(
                    select(CandidateWorkspaceArtifactModel)
                    .where(
                        CandidateWorkspaceArtifactModel.artifact_id
                        == str(artifact_id),
                        CandidateWorkspaceArtifactModel.tenant_id
                        == changeset.tenant_id,
                    )
                    .with_for_update()
                ).scalar_one_or_none()
                if artifact is None:
                    raise CandidateWorkspaceApplyError("artifact_not_found")
                if artifact.session_id != changeset.session_id:
                    raise CandidateWorkspaceApplyError("artifact_not_visible")
                if artifact.latest_revision_id != str(base_revision_id):
                    raise CandidateWorkspaceApplyError("stale_base_revision")
                latest_revision = db.execute(
                    select(CandidateWorkspaceArtifactRevisionModel).where(
                        CandidateWorkspaceArtifactRevisionModel.revision_id
                        == str(base_revision_id),
                        CandidateWorkspaceArtifactRevisionModel.tenant_id
                        == changeset.tenant_id,
                        CandidateWorkspaceArtifactRevisionModel.session_id
                        == changeset.session_id,
                        CandidateWorkspaceArtifactRevisionModel.artifact_id
                        == artifact.artifact_id,
                    )
                ).scalar_one_or_none()
                if latest_revision is None:
                    raise CandidateWorkspaceApplyError("revision_not_found")
                revision_id = str(uuid4())
                latest_format = resolve_format(None, {"content": latest_revision.content,
                    "metadata": latest_revision.metadata_json, "format": latest_revision.format}).format_id
                if artifact.status in {"read_only", "source", "generated_evidence"}:
                    raise CandidateWorkspaceApplyError("artifact_read_only")
                if latest_format == "document_v1":
                    raise CandidateWorkspaceApplyError("format_retired")
                if latest_format == "source_html_v1":
                    raise CandidateWorkspaceApplyError("artifact_read_only")
                # A deck or an output keeps its marker whatever metadata the operation carries.
                if latest_format in ("deck_html_v1", "output_html_v1"):
                    metadata = {**latest_revision.metadata_json, **metadata, "content_mode": latest_format}
                content = _canonical_workspace_write(deepcopy(payload.get("content")), metadata)
                revision_format = _revision_format(artifact.artifact_type, artifact.title, content, metadata)
                if revision_format in ("deck_html_v1", "output_html_v1"):
                    element_ids = {
                        segment['text_node_id'] for row in context_rows
                        if row.source_id == artifact.artifact_id for segment in row.segments
                    }
                    if element_ids:
                        try:
                            if revision_format == "deck_html_v1":
                                enforce_element_scope(latest_revision.content, content, element_ids)
                            else:
                                output_html_scope.enforce_element_scope(latest_revision.content, content, element_ids)
                        except DeckHTMLValidationError as exc:
                            raise CandidateWorkspaceApplyError(f'deck_contract_violation:{exc.rule}') from exc
                        except OutputHTMLValidationError as exc:
                            raise CandidateWorkspaceApplyError(f'output_contract_violation:{exc.rule}') from exc
                db.add(
                    CandidateWorkspaceArtifactRevisionModel(
                        revision_id=revision_id,
                        tenant_id=changeset.tenant_id,
                        session_id=changeset.session_id,
                        artifact_id=artifact.artifact_id,
                        parent_revision_id=str(base_revision_id),
                        revision_number=latest_revision.revision_number + 1,
                        content=content,
                        content_hash=workspace_content_hash(content),
                        metadata_json=metadata,
                        created_by_actor="assistant",
                        created_by_subject=None,
                        creation_reason="changeset_apply",
                        created_from_changeset_id=changeset.changeset_id,
                        client_save_id=None,
                        content_purged_at=None,
                        format=revision_format,
                        created_at=now,
                    )
                )
                artifact.latest_revision_id = revision_id
                artifact.updated_at = now
                continue

            if operation_type == "promote_staged_output":
                self._promote_candidate_workspace_staged_output(
                    db, changeset, payload, metadata, now, reserved_create_paths
                )
                continue

            raise CandidateWorkspaceApplyError(
                f"unsupported_operation:{operation_type}"
            )
