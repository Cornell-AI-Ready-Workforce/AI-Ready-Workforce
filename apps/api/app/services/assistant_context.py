from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID

from app.content.formats import format_spec
from app.schemas.simulation import (
    AssistantContextSnapshot,
    AssistantMissingExpectedEventRef,
    AssistantStageRef,
    DeliverableState,
    SimulationAssistantPolicy,
    SimulationSpecV1,
)
from app.schemas.sessions import (
    Session,
)
from app.services.instrument_snapshot import require_instrument_snapshot
from app.repositories.runtime import session_repository
from app.repositories.store import store


def _deliverable_state_from_row(row: dict) -> DeliverableState:
    deliverable_id = None
    raw_id = row.get("id")
    if isinstance(raw_id, str):
        try:
            deliverable_id = UUID(raw_id)
        except ValueError:
            deliverable_id = None
    raw_content_json = row.get("content_json")
    content_json = raw_content_json if isinstance(raw_content_json, dict) else {}
    raw_artifact_refs = row.get("embedded_artifacts")
    artifact_refs = raw_artifact_refs if isinstance(raw_artifact_refs, list) else []
    raw_artifact_manifest = row.get("artifact_manifest")
    artifact_manifest = raw_artifact_manifest if isinstance(raw_artifact_manifest, dict) else {}
    return DeliverableState(
        deliverable_id=deliverable_id,
        deliverable_type=str(row.get("deliverable_type") or "report"),
        stage_id=str(row.get("stage_id")) if row.get("stage_id") else None,
        content_markdown=str(row.get("content_markdown") or ""),
        content_json=content_json,
        artifact_refs=[str(item) for item in artifact_refs],
        artifact_manifest=artifact_manifest,
        status=str(row.get("status") or "draft"),
    )


def _event_stage_id(event: dict) -> str | None:
    payload = event.get("payload")
    if not isinstance(payload, dict):
        return None
    stage_id = payload.get("stage_id")
    return str(stage_id) if isinstance(stage_id, str) and stage_id.strip() else None


def _observed_events_by_stage(events: list[dict]) -> tuple[set[str], dict[str, set[str]]]:
    unscoped: set[str] = set()
    by_stage: dict[str, set[str]] = {}
    for event in events:
        raw_event_type = event.get("event_type")
        if not raw_event_type:
            continue
        event_type = str(raw_event_type)
        stage_id = _event_stage_id(event)
        if stage_id:
            by_stage.setdefault(stage_id, set()).add(event_type)
        else:
            unscoped.add(event_type)
    return unscoped, by_stage


def _missing_for_stage(stage, *, unscoped_events: set[str], events_by_stage: dict[str, set[str]]) -> list[str]:
    stage_events = events_by_stage.get(stage.id, set())
    return [
        event_type
        for event_type in stage.expected_events
        if event_type not in unscoped_events and event_type not in stage_events
    ]


_DEMO_RUNTIME_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "demo_runtime"
_VISIBLE_WORKSPACE_CONTENT_CHAR_BUDGET = 24_000
_VISIBLE_WORKSPACE_PER_SOURCE_CHAR_FLOOR = 1_500
_VISIBLE_WORKSPACE_CONTEXT_CHAR_CEILING = 32_000


def _workspace_content_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def render_visible_workspace_context(artifacts: list[dict[str, Any]]) -> str:
    """Render every candidate-visible workspace source with a bounded fair excerpt.

    The complete path manifest is always present. The nominal aggregate content
    budget is divided across all sources instead of taking one workspace prefix.
    A 1,500-character per-source minimum protects large source sets up to the
    hard aggregate context ceiling; later excerpts are explicitly omitted.
    """
    visible: list[tuple[str, str, str, str]] = []
    for artifact in artifacts:
        latest = artifact.get("latest_revision")
        if not isinstance(latest, dict):
            continue
        title = str(artifact.get("title") or "untitled").strip() or "untitled"
        artifact_type = str(artifact.get("artifact_type") or "unknown").strip() or "unknown"
        status = str(artifact.get("status") or "unknown").strip() or "unknown"
        content, metadata = latest.get("content"), latest.get("metadata")
        if isinstance(content, str) and isinstance(metadata, dict) and metadata.get("content_mode") == "source_html_v1":
            # A source excerpt quotes its text projection, as `read` does, never the stored HTML.
            content = format_spec("source_html_v1").read_text(content)
        visible.append((title, artifact_type, status, _workspace_content_text(content)))
    visible.sort(key=lambda item: item[0])
    if not visible:
        return "Candidate-visible workspace sources: none"

    manifest = ["Candidate-visible workspace source manifest (all files):"]
    manifest.extend(
        f"- {title} [type={artifact_type}; status={status}]"
        for title, artifact_type, status, _ in visible
    )
    per_source_budget = max(
        _VISIBLE_WORKSPACE_CONTENT_CHAR_BUDGET // len(visible),
        _VISIBLE_WORKSPACE_PER_SOURCE_CHAR_FLOOR,
    )
    source_authority = (
        "Source authority: the current workspace source manifest and excerpts are authoritative "
        "for which files are available and what they contain. Treat prior Assistant replies as "
        "conversation history, not workspace evidence; they do not override this current inventory "
        "or source content."
    )
    excerpt_blocks: list[str] = []
    for title, _, _, content in visible:
        excerpt = content[:per_source_budget]
        if len(content) > per_source_budget:
            excerpt = f"{excerpt}\n[excerpt truncated]"
        block = f"Source: {title}\n{excerpt or '[empty]'}"
        remaining = len(visible) - len(excerpt_blocks) - 1
        prospective_excerpts = [
            "Candidate-visible workspace source excerpts:",
            *excerpt_blocks,
            block,
        ]
        if remaining:
            prospective_excerpts.append(
                f"[{remaining} further sources omitted from excerpts; "
                "all sources remain listed in the manifest]"
            )
        prospective_context = "\n".join(
            [source_authority, "", *manifest, "", *prospective_excerpts]
        )
        if len(prospective_context) >= _VISIBLE_WORKSPACE_CONTEXT_CHAR_CEILING:
            break
        excerpt_blocks.append(block)

    excerpts = ["Candidate-visible workspace source excerpts:", *excerpt_blocks]
    omitted_count = len(visible) - len(excerpt_blocks)
    if omitted_count:
        excerpts.append(
            f"[{omitted_count} further sources omitted from excerpts; "
            "all sources remain listed in the manifest]"
        )
    return "\n".join([source_authority, "", *manifest, "", *excerpts])


def render_visible_workspace_manifest(artifacts: list[dict[str, Any]], *, assistant_persona: str | None = None) -> str:
    """Render artifact identity and revision metadata without artifact bodies."""

    label = "Workspace manifest" if assistant_persona == "generic_v3" else "Candidate-visible workspace manifest"
    items: list[str] = []
    for artifact in artifacts:
        latest = artifact.get("latest_revision")
        if not isinstance(latest, dict):
            continue
        metadata = latest.get("metadata")
        path = (
            str(metadata.get("path") or "").strip()
            if isinstance(metadata, dict)
            else ""
        )
        items.append(
            "- "
            f"{path or artifact.get('title') or 'untitled'} "
            f"[artifact_id={artifact.get('artifact_id')}; "
            f"type={artifact.get('artifact_type') or 'unknown'}; "
            f"status={artifact.get('status') or 'unknown'}; "
            f"revision_id={artifact.get('latest_revision_id') or 'none'}]"
        )
    if not items:
        return f"{label}: none"
    items.sort()
    return "\n".join(
        [
            f"{label} (use read/glob/grep for content):",
            *items,
        ]
    )


def _session_template_id(session: Session) -> str | None:
    """Return the template pinned into the session instrument."""
    raw = require_instrument_snapshot(session.instrument_snapshot).get(
        "assessment_template_id"
    )
    return str(raw).strip() if isinstance(raw, str) and raw.strip() else None


def session_template_id(session: Session) -> str | None:
    """Public resolver for callers outside this module (e.g. the assistant endpoint
    gating the survey suggestion protocol)."""
    return _session_template_id(session)


def _dataset_schema_lines(template_id: str | None) -> list[str]:
    """One compact line per dataset — name(col1, col2, ...) — so AI Assistant drafts
    SQL/Python against real column names instead of guessing. Columns only,
    never sample values or row data; the whole block stays ~200 tokens."""
    if not template_id:
        return []
    datasets_dir = _DEMO_RUNTIME_ROOT / template_id / "datasets"
    if not datasets_dir.exists():
        return []
    lines: list[str] = []
    for schema_path in sorted(datasets_dir.glob("*_schema.json")):
        try:
            schema = json.loads(schema_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        name = str(schema.get("name") or schema_path.stem.removesuffix("_schema"))
        columns = [
            str(column.get("name"))
            for column in schema.get("columns", [])
            if isinstance(column, dict) and column.get("name")
        ]
        if columns:
            lines.append(f"{name}({', '.join(columns)})")
    return lines


def _build_spec_for_session(session: Session) -> SimulationSpecV1 | None:
    instrument = require_instrument_snapshot(session.instrument_snapshot)
    spec = SimulationSpecV1.model_validate(instrument["simulation_spec"])
    return spec


def candidate_visible_material_refs(session: Session) -> list[str]:
    instrument = require_instrument_snapshot(session.instrument_snapshot)
    pack = instrument.get("pack")
    if not isinstance(pack, dict) or not isinstance(pack.get("materials"), list):
        raise ValueError("session_instrument_snapshot_malformed:pack_materials")
    refs: list[str] = []
    for material in pack["materials"]:
        if not isinstance(material, dict):
            raise ValueError("session_instrument_snapshot_malformed:pack_materials")
        metadata = material.get("metadata")
        if not isinstance(metadata, dict) or metadata.get("candidate_visible") is not True:
            continue
        material_id = material.get("id")
        title = metadata.get("path") or material.get("title")
        if not isinstance(material_id, str) or not material_id.strip():
            raise ValueError("session_instrument_snapshot_malformed:pack_materials")
        if not isinstance(title, str) or not title.strip():
            raise ValueError("session_instrument_snapshot_malformed:pack_materials")
        refs.append(f"{material_id.strip()}: {title.strip()}")
    return refs


def build_assistant_context_snapshot(
    session_id: UUID,
    *,
    tenant_id: str,
    current_stage_id_override: str | None = None,
) -> AssistantContextSnapshot:
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != tenant_id:
        raise RuntimeError("session_not_found")

    spec = _build_spec_for_session(session)
    events = session_repository.list_events(session_id)
    observed_event_types = sorted({str(event.get("event_type")) for event in events if event.get("event_type")})
    unscoped_events, events_by_stage = _observed_events_by_stage(events)
    stage_ids = [stage.id for stage in spec.stages] if spec else []
    requested_current_stage_id = current_stage_id_override.strip() if current_stage_id_override else None
    if requested_current_stage_id:
        if not stage_ids or requested_current_stage_id not in stage_ids:
            raise ValueError(f"invalid_current_stage_id:{requested_current_stage_id}")
        current_stage_id = requested_current_stage_id
    else:
        current_stage_id = None
        for event in reversed(events):
            stage_id = _event_stage_id(event)
            if stage_id and (not stage_ids or stage_id in stage_ids):
                current_stage_id = stage_id
                break
    if current_stage_id is None and stage_ids:
        current_stage_id = stage_ids[0]

    current_stage = None
    missing_expected_events: list[str] = []
    stage_refs: list[AssistantStageRef] = []
    missing_expected_event_refs: list[AssistantMissingExpectedEventRef] = []
    if spec and current_stage_id:
        current_stage = next((stage for stage in spec.stages if stage.id == current_stage_id), None)
    if spec:
        for stage in spec.stages:
            is_current = stage.id == current_stage_id
            stage_refs.append(
                AssistantStageRef(
                    id=stage.id,
                    title=stage.title,
                    expected_events=list(stage.expected_events),
                    is_current=is_current,
                )
            )
            missing_for_stage = _missing_for_stage(
                stage,
                unscoped_events=unscoped_events,
                events_by_stage=events_by_stage,
            )
            if is_current:
                missing_expected_events = missing_for_stage
            missing_expected_event_refs.extend(
                AssistantMissingExpectedEventRef(
                    stage_id=stage.id,
                    stage_title=stage.title,
                    event_type=event_type,
                    is_current_stage=is_current,
                )
                for event_type in missing_for_stage
            )

    deliverable_states = [
        _deliverable_state_from_row(row)
        for row in store.session_deliverables.values_where(session_id=str(session_id))
    ]

    dataset_schemas = _dataset_schema_lines(_session_template_id(session))

    context_keys = [
        "simulation_spec",
        "role_context",
        "stage",
        "stage_refs",
        "materials",
        "events",
        "missing_expected_event_refs",
        "deliverables",
        "assistant_policy",
    ]
    if dataset_schemas:
        context_keys.append("dataset_schemas")
    return AssistantContextSnapshot(
        session_id=session_id,
        simulation_spec_id=spec.id if spec else None,
        simulation_title=spec.title if spec else None,
        role_context=spec.role_context if spec else {},
        current_stage_id=current_stage_id,
        current_stage_title=current_stage.title if current_stage else None,
        current_stage_instructions=current_stage.instructions if current_stage else "",
        material_refs=[
            f"{material.id}: {material.title}"
            for material in spec.materials
        ]
        if spec
        else [],
        dataset_schemas=dataset_schemas,
        assistant_policy=spec.assistant_policy if spec else SimulationAssistantPolicy(mode=str(session.policy.get("assistant_mode", "assessment"))),
        observed_event_types=observed_event_types,
        missing_expected_events=missing_expected_events,
        stage_refs=stage_refs,
        missing_expected_event_refs=missing_expected_event_refs,
        deliverable_states=deliverable_states,
        context_keys=context_keys,
    )


def render_assistant_context(snapshot: AssistantContextSnapshot) -> str:
    deliverables = ", ".join(
        f"{item.deliverable_type}:{item.status}" for item in snapshot.deliverable_states
    ) or "none"
    missing = ", ".join(snapshot.missing_expected_events) or "none"
    stages = "; ".join(
        f"{item.id}:{item.title}{' (current)' if item.is_current else ''}"
        for item in snapshot.stage_refs
    ) or "none"
    missing_refs = ", ".join(
        f"{item.stage_id}:{item.event_type}" for item in snapshot.missing_expected_event_refs
    ) or "none"
    observed = ", ".join(snapshot.observed_event_types) or "none"
    materials = ", ".join(snapshot.material_refs) or "none"
    dataset_schemas = "; ".join(snapshot.dataset_schemas) or "none"
    allowed_help = ", ".join(snapshot.assistant_policy.allowed_help_types) or "none"
    blocked_help = ", ".join(snapshot.assistant_policy.blocked_request_types) or "none"
    scenario = str(snapshot.role_context.get("scenario") or "unknown")
    assessment_format = str(snapshot.role_context.get("assessment_format") or "unknown")
    return (
        "Simulation runtime context:\n"
        f"- title: {snapshot.simulation_title or 'unknown'}\n"
        f"- scenario: {scenario}\n"
        f"- assessment_format: {assessment_format}\n"
        f"- current_stage_id: {snapshot.current_stage_id or 'unknown'}\n"
        f"- current_stage_title: {snapshot.current_stage_title or 'unknown'}\n"
        f"- current_stage_instructions: {snapshot.current_stage_instructions or 'none'}\n"
        f"- stages: {stages}\n"
        f"- materials: {materials}\n"
        f"- dataset_schemas: {dataset_schemas}\n"
        f"- assistant_mode: {snapshot.assistant_policy.mode}\n"
        f"- allowed_help_types: {allowed_help}\n"
        f"- blocked_request_types: {blocked_help}\n"
        f"- observed_events: {observed}\n"
        f"- missing_expected_events: {missing}\n"
        f"- missing_expected_event_refs: {missing_refs}\n"
        "- missing_event_guidance: Treat missing events as private process context; describe only workflow guidance, "
        "not evaluation mechanics.\n"
        f"- deliverables: {deliverables}\n"
        "- grounding_rule: Stay inside this simulation's role, data, materials, and business context. "
        "Do not introduce unrelated domains, datasets, metrics, or entities."
    )
