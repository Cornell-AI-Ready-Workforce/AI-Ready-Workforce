"""Read results for the immutable attempt source files, preloaded into each Assistant turn."""

from __future__ import annotations

from typing import Any

from app.services.ai_assistant_tools import (
    AssistantToolError, _artifact_read_result, _dict, _session_payload,
)
from app.services.assistant_read_truncation import _truncate_read_result
from app.services.candidate_workspace import workspace_service
from app.services.instrument_snapshot import require_instrument_snapshot


def preload_attempt_source_pack_reads(session_id: str, attached_source_ids: frozenset[str]) -> list[dict[str, Any]]:
    """Return the attached immutable attempt sources as capped read-equivalent results."""
    session = _session_payload(session_id)
    instrument = require_instrument_snapshot(
        _dict(session.get("instrument_snapshot"))
    )
    pack = instrument.get("pack")
    if not isinstance(pack, dict):
        raise AssistantToolError("session_instrument_snapshot_malformed:pack")
    pack_id = str(pack.get("id") or "").strip()
    materials = pack.get("materials")
    if not pack_id or not isinstance(materials, list):
        raise AssistantToolError(
            "session_instrument_snapshot_malformed:pack_materials"
        )
    source_material_ids: set[str] = set()
    for material in materials:
        if not isinstance(material, dict):
            raise AssistantToolError(
                "session_instrument_snapshot_malformed:pack_materials"
            )
        metadata = material.get("metadata")
        reference = material.get("reference")
        if not isinstance(metadata, dict) or not isinstance(reference, dict):
            raise AssistantToolError(
                "session_instrument_snapshot_malformed:pack_materials"
            )
        if metadata.get("candidate_visible") is not True or metadata.get(
            "ai_draft"
        ) is True:
            continue
        material_id = str(reference.get("material_id") or "").strip()
        source_pack_id = str(reference.get("source_pack_id") or "").strip()
        if not material_id or source_pack_id != pack_id:
            raise AssistantToolError(
                "session_instrument_snapshot_malformed:pack_materials"
            )
        source_material_ids.add(material_id)

    results: list[dict[str, Any]] = []
    for artifact in workspace_service.list_artifacts(session_id):
        latest = artifact.get("latest_revision")
        metadata = latest.get("metadata") if isinstance(latest, dict) else None
        if (
            artifact.get("status") != "source"
            or str(artifact.get("artifact_id")) not in attached_source_ids
            or not isinstance(metadata, dict)
            or str(metadata.get("source_pack_id") or "") != pack_id
            or str(metadata.get("material_id") or "") not in source_material_ids
        ):
            continue
        results.append(_truncate_read_result(_artifact_read_result(artifact)))
    return sorted(
        results,
        key=lambda result: (
            str(result.get("path") or ""),
            str(result.get("artifact_id") or ""),
        ),
    )
