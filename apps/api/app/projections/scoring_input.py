from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.content.formats import resolve_format
from app.events.scoring_evidence import scoring_evidence_projection
from app.projections.stream import StreamSlice, StreamSliceError, validate_stream_slice
from app.schemas.sessions import Session
from app.services.instrument_snapshot import (
    InstrumentSnapshotError,
    require_instrument_snapshot,
)
from app.services.observable_evidence import term_matches
from app.services.scoring import compute_objective_metrics


CANDIDATE_CAPABILITY_MANIFEST_VERSION = "2.0"
_CONTENT_MODES = frozenset({"full", "summary"})
_DIRECT_EDIT_ARTIFACT_TYPES = frozenset(
    {"csv", "html", "htm", "json", "markdown", "md", "text", "txt",
     # Semantic document_v1 outputs expose the Work-tab direct Save.
     "document", "email"}
)


@dataclass(frozen=True)
class ScoringInput:
    score_input: str
    candidate_response_sections: list[str]
    objective_metrics: dict[str, Any]
    task_prompt: str | None
    memory_context: str | None
    rubric: dict[str, Any] | None
    task_family_version: str | None
    candidate_capability_manifest: dict[str, Any]


def _assembled_parts(parts: list[str | None]) -> list[str]:
    assembled: list[str] = []
    seen: set[str] = set()
    for part in parts:
        normalized = str(part or "").strip()
        canonical = re.sub(r"\s+", " ", normalized).lower()
        if not canonical or canonical in seen:
            continue
        seen.add(canonical)
        assembled.append(normalized)
    return assembled


def _assembled_text(parts: list[str | None]) -> str:
    return "\n\n".join(_assembled_parts(parts))


def _candidate_material_path(material: dict[str, Any]) -> str:
    metadata = material.get("metadata")
    if not isinstance(metadata, dict):
        raise StreamSliceError("candidate_capability_material_metadata_malformed")
    for value in (
        metadata.get("path"),
        metadata.get("artifact_name"),
        material.get("title"),
    ):
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise StreamSliceError("candidate_capability_material_path_missing")


def _simulation_material_path(material: dict[str, Any]) -> str:
    metadata = material.get("metadata")
    if not isinstance(metadata, dict):
        raise StreamSliceError("candidate_capability_material_metadata_malformed")
    for value in (metadata.get("path"), metadata.get("artifact_name")):
        if isinstance(value, str) and value.strip():
            return value.strip()

    source_ref = material.get("source_ref")
    if (
        isinstance(source_ref, str)
        and source_ref.strip()
        and ("/" in source_ref or "." in source_ref)
    ):
        return source_ref.strip()
    for value in (material.get("title"), source_ref, material.get("id")):
        if isinstance(value, str) and value.strip():
            return value.strip()
    raise StreamSliceError("candidate_capability_material_path_missing")


def _candidate_material_type(
    material: dict[str, Any],
    *,
    path: str,
) -> str:
    metadata = material["metadata"]
    explicit = metadata.get("artifact_type")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().lower()
    suffix = path.rsplit(".", 1)[-1].strip().lower() if "." in path else ""
    return suffix or "unknown"


def _simulation_material_type(
    material: dict[str, Any],
    *,
    path: str,
) -> str:
    metadata = material["metadata"]
    for value in (metadata.get("artifact_type"), material.get("material_type")):
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    suffix = path.rsplit(".", 1)[-1].strip().lower() if "." in path else ""
    return suffix or "unknown"


def _candidate_content_mode(
    material: dict[str, Any],
    *,
    artifact_type: str,
) -> str:
    metadata = material["metadata"]
    explicit = metadata.get("content_mode")
    if explicit is not None:
        if not isinstance(explicit, str):
            raise StreamSliceError("candidate_capability_content_mode_invalid")
        normalized = explicit.strip().lower()
        # The format markers are rendering modes; for the scoring access
        # boundary each means full candidate access.
        if normalized in {"document_v1", "deck_html_v1", "output_html_v1", "source_html_v1"}:
            return "full"
        if normalized not in _CONTENT_MODES:
            raise StreamSliceError("candidate_capability_content_mode_invalid")
        return normalized

    # This is the Candidate Workspace's current truthful access boundary: a
    # one-line CSV/PDF body is a prose profile, not the underlying file. F-017
    # can replace those assets and mark them ``content_mode=full`` without
    # changing this scoring contract.
    body = str(material.get("content") or "").strip()
    if artifact_type in {"csv", "pdf"} and body and "\n" not in body:
        return "summary"
    return "full"


def candidate_capability_manifest(
    instrument_snapshot: dict[str, Any],
    *,
    workspace_runtime: str | None,
    direct_edit_capability_version: str | None,
) -> dict[str, Any]:
    """Project the exact candidate-visible source/edit boundary for scoring.

    The manifest deliberately excludes material ids, bodies, reviewer-only
    keys, and other authoring fields except candidate-visible titles. Evaluators
    receive only what the candidate could open, its displayed title, and which
    revision mechanisms were available.
    """
    try:
        instrument = require_instrument_snapshot(instrument_snapshot)
    except InstrumentSnapshotError as exc:
        raise StreamSliceError(str(exc)) from exc
    pack = instrument.get("pack")
    if not isinstance(pack, dict) or not isinstance(pack.get("materials"), list):
        raise StreamSliceError("candidate_capability_pack_materials_malformed")
    simulation_spec = instrument.get("simulation_spec")
    if not isinstance(simulation_spec, dict) or not isinstance(
        simulation_spec.get("materials"), list
    ):
        raise StreamSliceError("candidate_capability_simulation_materials_malformed")

    artifacts_by_path: dict[str, dict[str, Any]] = {}
    # Simulation materials are rendered by the standard simulator. Cowork
    # sessions render only explicitly candidate-visible frozen pack material,
    # so including case-level simulation artifacts there would invent access.
    if workspace_runtime != "candidate_workspace":
        for raw_material in simulation_spec["materials"]:
            if not isinstance(raw_material, dict):
                raise StreamSliceError("candidate_capability_material_malformed")
            metadata = raw_material.get("metadata")
            if not isinstance(metadata, dict):
                raise StreamSliceError("candidate_capability_material_metadata_malformed")
            path = _simulation_material_path(raw_material)
            artifact_type = _simulation_material_type(raw_material, path=path)
            artifacts_by_path[path] = {
                "path": path,
                "title": raw_material.get("title", path),
                "artifact_type": artifact_type,
                "content_mode": _candidate_content_mode(
                    raw_material,
                    artifact_type=artifact_type,
                ),
                "edit_mechanisms": ["read_only"],
            }

    for raw_material in pack["materials"]:
        if not isinstance(raw_material, dict):
            raise StreamSliceError("candidate_capability_material_malformed")
        metadata = raw_material.get("metadata")
        if not isinstance(metadata, dict):
            raise StreamSliceError("candidate_capability_material_metadata_malformed")
        candidate_visible = metadata.get("candidate_visible")
        if candidate_visible is None:
            # Legacy packs did not classify reviewer and candidate material.
            # Never infer visibility from an unmarked pack; any candidate-facing
            # legacy source is already represented by simulation_spec.materials.
            continue
        if not isinstance(candidate_visible, bool):
            raise StreamSliceError("candidate_capability_material_visibility_invalid")
        if not candidate_visible:
            continue
        path = _candidate_material_path(raw_material)
        artifact_type = _candidate_material_type(raw_material, path=path)
        artifacts_by_path[path] = {
            "path": path,
            "title": raw_material.get("title", path),
            "artifact_type": artifact_type,
            "content_mode": _candidate_content_mode(
                raw_material,
                artifact_type=artifact_type,
            ),
            "edit_mechanisms": (
                ["change_set", "direct_edit"]
                if metadata.get("ai_draft") is True
                and workspace_runtime == "candidate_workspace"
                and direct_edit_capability_version == "1.0"
                and artifact_type in _DIRECT_EDIT_ARTIFACT_TYPES
                else ["change_set"]
                if metadata.get("ai_draft") is True
                else ["read_only"]
            ),
        }
    artifacts = sorted(
        artifacts_by_path.values(),
        key=lambda item: (
            item["path"],
            item["artifact_type"],
            item["content_mode"],
            tuple(item["edit_mechanisms"]),
        ),
    )
    topics = instrument.get("flow_config", {}).get("coaching_topics", [])
    sources = instrument.get("flow_config", {}).get("coaching_sources", {})
    checks = instrument.get("flow_config", {}).get("coaching_checks", {})
    coaching_terms = {topic: list(dict.fromkeys(
        term for material in pack["materials"]
        if material.get("metadata", {}).get("candidate_visible") is False
        for hook in material.get("metadata", {}).get("hooks", []) if hook.get("check_index") == index
        and term_matches(topic, hook.get("title", ""))
        for term in [*hook.get("detection_terms", []), *hook.get("resolution_terms", [])]
    )) for topic, index in checks.items()}

    read_only_paths = {
        artifact["path"] for artifact in artifacts
        if artifact["edit_mechanisms"] == ["read_only"]
    }
    for topic, path in sources.items():
        if path not in read_only_paths:
            raise ValueError(f"coaching_source_not_read_only_artifact: {topic} -> {path}")
    return {
        **({"coaching_topics": list(topics)} if topics else {}),
        **({"coaching_sources": dict(sources)} if sources else {}),
        **({"coaching_checks": dict(checks)} if checks else {}),
        **({"coaching_terms": coaching_terms} if coaching_terms else {}),
        "version": CANDIDATE_CAPABILITY_MANIFEST_VERSION,
        "artifacts": artifacts,
    }


def candidate_source_contents(
    instrument_snapshot: dict[str, Any], manifest: dict[str, Any],
) -> dict[str, str]:
    """Full candidate-visible source text (its `material_scoring_text`), used only for judgment support annotation."""
    sources = {}
    for artifact in manifest.get("artifacts", []):
        if artifact.get("content_mode") != "full" or artifact.get("edit_mechanisms") != ["read_only"]:
            continue
        for container in ("pack", "simulation_spec"):
            for material in instrument_snapshot.get(container, {}).get("materials", []):
                metadata = material.get("metadata", {})
                if metadata.get("candidate_visible") is False:
                    continue
                names = (
                    metadata.get("path"), metadata.get("artifact_name"),
                    material.get("title"), material.get("source_ref"), material.get("id"),
                )
                if artifact["path"] in names and isinstance(material.get("content"), str):
                    sources[artifact["path"]] = resolve_format(None, material).material_scoring_text(material["content"])
                    break
    return sources


def scoring_events(
    stream: StreamSlice,
    session_policy: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    events = scoring_evidence_projection(stream.events)
    revision_paths = {(revision["artifact_id"], revision["revision_id"]): revision.get("metadata", {}).get("path")
                      for revision in stream.artifact_revisions if revision.get("created_by_actor") == "candidate"}
    for index, event in enumerate(events):
        payload = event["payload"]
        path = revision_paths.get((payload.get("artifact_id"), payload.get("revision_id")))
        if event["event_type"] == "artifact_revision_saved" and event.get("actor") == "candidate" and path:
            events[index] = {**event, "payload": {"artifact_path": path, **payload}}
    paths = {r["artifact_id"]: r.get("metadata", {}).get("path") for r in stream.artifact_revisions if r.get("metadata", {}).get("path")}
    changesets = {c["changeset_id"]: c for c in stream.change_sets}
    for index, event in enumerate(events):
        payload = event["payload"]
        changeset = changesets.get(payload.get("changeset_id"))
        if changeset is not None:
            artifact_paths = sorted({path for op in changeset.get("operations", [])
                                     if (path := paths.get(op.get("target_artifact_id")) or op.get("operation_payload", {}).get("metadata", {}).get("path"))})
            events[index] = {**event, "payload": {**payload, "artifact_paths": artifact_paths}}
    if session_policy is None or session_policy.get("raw_content_opt_in") is not True:
        return events
    previous_bodies = {}
    prior_by_revision = {}
    for revision in sorted(stream.artifact_revisions, key=lambda row: str(row.get("created_at") or "")):
        artifact_id = revision["artifact_id"]
        if artifact_id in previous_bodies:
            prior_by_revision[revision["revision_id"]] = previous_bodies[artifact_id]
        if revision.get("content") is not None:
            previous_bodies[artifact_id] = resolve_format(None, revision).scoring_text(revision["content"])
    for index, event in enumerate(events):
        payload = event["payload"]
        changeset = changesets.get(payload.get("changeset_id"))
        if changeset is not None:
            events[index] = {**event, "payload": {**payload, "operations": changeset.get("operations", [])}}
        elif event["event_type"] == "artifact_revision_saved" and event.get("actor") == "candidate" and payload.get("revision_id") in prior_by_revision:
            events[index] = {**event, "payload": {**payload, "prior_revision_body": prior_by_revision[payload["revision_id"]][:8000]}}
    bodies = {
        message["message_id"]: message["body"]
        for message in stream.messages
        if message.get("role") == "candidate"
        and isinstance(message.get("body"), str)
        and message["body"]
    }
    revisions = {
        revision["revision_id"]: revision
        for revision in stream.artifact_revisions
        if revision.get("created_by_actor") == "candidate"
        and revision.get("content") is not None
    }
    for index, event in enumerate(events):
        payload = event["payload"]
        if event["event_type"] == "artifact_revision_saved" and event.get("actor") == "candidate":
            revision = revisions.get(payload.get("revision_id"))
            if revision is not None and revision.get("artifact_id") == payload.get("artifact_id"):
                body = resolve_format(None, revision).scoring_text(revision["content"])
                events[index] = {**event, "payload": {**payload, "revision_body": body[:8000],
                                                     "revision_body_truncated": len(body) > 8000}}
            continue
        if event["event_type"] != "workspace_message_appended" or payload.get("role") != "candidate":
            continue
        if isinstance(payload.get("body"), str) and payload["body"]:
            continue
        body = bodies.get(payload.get("message_id"))
        if body is not None:
            events[index] = {**event, "payload": {**payload, "body": body[:4000],
                                                  **({"body_truncated": True} if len(body) > 4000 else {})}}
    return events


def scoring_input(
    stream: StreamSlice,
    *,
    session: Session,
    task_prompt: str | None,
    memory_context: str | None,
    rubric: dict[str, Any] | None,
    task_family_version: str | None,
    deliverable_text: str | None = None,
    oral_bundle: str | None = None,
    candidate_response_sections: list[str] | None = None,
) -> ScoringInput:
    validate_stream_slice(stream)
    if str(session.id) != stream.session_id or session.tenant_id != stream.tenant_id:
        raise StreamSliceError("session_stream_mismatch")
    score_text = _assembled_text([session.final_response, deliverable_text, oral_bundle])
    response_sections = _assembled_parts(
        candidate_response_sections
        if candidate_response_sections is not None
        else [session.final_response, deliverable_text, oral_bundle]
    )
    manifest = candidate_capability_manifest(
        session.instrument_snapshot,
        workspace_runtime=str(session.policy.get("workspace_runtime") or "")
        if isinstance(session.policy, dict) else None,
        direct_edit_capability_version=str(session.policy.get("direct_edit_capability_version") or "")
        if isinstance(session.policy, dict) else None,
    )
    return ScoringInput(
        score_input=score_text,
        candidate_response_sections=response_sections,
        objective_metrics=compute_objective_metrics(
            scoring_events(stream, session.policy),
            clock_events=stream.events,
            final_response=score_text,
            candidate_capability_manifest=manifest,
        ),
        task_prompt=task_prompt,
        memory_context=memory_context,
        rubric=rubric,
        task_family_version=task_family_version,
        candidate_capability_manifest=manifest,
    )
