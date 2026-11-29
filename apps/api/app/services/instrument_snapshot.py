"""Resolve and freeze the complete assessment instrument at session creation."""

from __future__ import annotations

import math
from copy import deepcopy
from typing import Any
from uuid import UUID

from aiw_scoring.engine_api import unit_sha256

from app.schemas.cases import Rubric
from app.schemas.instrument_integrity import InstrumentSnapshotError, require_instrument_snapshot
from app.schemas.task_families import TaskFamily
from app.repositories.family_content import FamilyContent
from app.services.data_pack_validation import (
    DataPackValidationError,
    attempt_by_key,
)
from app.repositories.runtime import case_repository
from app.services.simulation_runtime import build_simulation_spec
from app.services.case_blueprints import hydrate_case_blueprint
from app.repositories.store import store


INSTRUMENT_SNAPSHOT_VERSION = "1.1"
_SESSION_SCORING_POLICY_FIELDS = (
    "async_oral_defense_required",
    "case_stage",
    "demo_mode",
    "oral_defense_required",
    "oral_required_clip_types",
    "oral_weight",
    "sample_script_version",
)
_ORAL_BOOLEAN_POLICY_FIELDS = (
    "async_oral_defense_required",
    "oral_defense_required",
)
_ORAL_CLIP_TYPES = frozenset({"presentation", "follow_up_1", "follow_up_2"})


def _session_scoring_policy(
    policy: dict[str, Any] | None,
) -> dict[str, Any]:
    source = policy if isinstance(policy, dict) else {}
    frozen = {
        field: deepcopy(source[field])
        for field in _SESSION_SCORING_POLICY_FIELDS
        if field in source
    }
    for field in _ORAL_BOOLEAN_POLICY_FIELDS:
        if field in frozen and not isinstance(frozen[field], bool):
            raise InstrumentSnapshotError(f"session_scoring_policy_invalid:{field}")
    if "oral_required_clip_types" in frozen:
        clip_types = frozen["oral_required_clip_types"]
        if (
            not isinstance(clip_types, list)
            or any(not isinstance(item, str) or item not in _ORAL_CLIP_TYPES for item in clip_types)
        ):
            raise InstrumentSnapshotError(
                "session_scoring_policy_invalid:oral_required_clip_types"
            )
    if "oral_weight" in frozen:
        weight = frozen["oral_weight"]
        if (
            isinstance(weight, bool)
            or not isinstance(weight, (int, float))
            or not math.isfinite(float(weight))
            or not 0 <= float(weight) <= 1
        ):
            raise InstrumentSnapshotError("session_scoring_policy_invalid:oral_weight")
    return frozen


def _rubric_owner_tenant_id(
    rubric_id: UUID,
    *,
    tenant_id: str,
    content: FamilyContent | None = None,
) -> str | None:
    row = (content.rubrics if content is not None else store.rubrics).get(rubric_id)
    if row is None:
        raise InstrumentSnapshotError("instrument_rubric_row_not_found")
    owner_tenant_id = row.get("owner_tenant_id")
    if owner_tenant_id is not None and owner_tenant_id != tenant_id:
        raise InstrumentSnapshotError("instrument_rubric_not_found_for_tenant")
    return owner_tenant_id


def _material_snapshot(source_pack_id: UUID, material: Any) -> dict[str, Any]:
    return {
        "id": material.id,
        "reference": {
            "source_pack_id": str(source_pack_id),
            "material_id": material.id,
        },
        "title": material.title,
        "metadata": material.metadata,
        # Content is copied because SourcePack rows remain editable in place;
        # runtime consumers use this structurally validated session-time value.
        "content": material.content,
    }


def build_instrument_snapshot(
    task_family: TaskFamily,
    *,
    tenant_id: str,
    attempt_key: str | None = None,
    attempt_index: int | None = None,
    task_variant_id: UUID | None = None,
    assistant_mode: str = "assessment",
    assessment_template_id: str | None = None,
    session_policy: dict[str, Any] | None = None,
    content: FamilyContent | None = None,
) -> dict[str, Any]:
    """Return a complete, JSON-safe, immutable session instrument.

    Resolution happens once, before the session row is inserted. Consumers must
    use this payload directly and never re-read current authoring rows.
    """
    try:
        selected = attempt_by_key(
            task_family,
            tenant_id=tenant_id,
            attempt_key=attempt_key,
            attempt_index=attempt_index,
            content=content,
        )
    except DataPackValidationError as exc:
        raise InstrumentSnapshotError(str(exc)) from exc

    variant = selected.variant
    if task_variant_id is not None:
        requested = next(
            (
                candidate
                for candidate in task_family.variants
                if candidate.id == task_variant_id
            ),
            None,
        )
        if requested is None:
            raise InstrumentSnapshotError("instrument_task_variant_not_found")
        if (
            selected.config.task_variant_id is not None
            and selected.config.task_variant_id != requested.id
        ):
            raise InstrumentSnapshotError(
                "instrument_task_variant_not_allowed_for_attempt"
            )
        variant = requested

    case = content.case if content is not None else case_repository.get_case(task_family.case_id)
    if case is None or case.tenant_id != tenant_id:
        raise InstrumentSnapshotError("instrument_case_not_found_for_tenant")
    hydrated_case = hydrate_case_blueprint(case)

    pack = selected.source_pack
    if pack is None:
        raise InstrumentSnapshotError(
            f"instrument_source_pack_required:{selected.config.key}"
        )
    pack_payload: dict[str, Any] = {
        **pack.model_dump(mode="json"),
        "id": str(pack.id),
        "variant": selected.config.pack_variant,
        "materials": [
            _material_snapshot(pack.id, material)
            for material in pack.materials
        ],
    }

    selected_family = task_family.model_copy(
        update={
            "variants": [variant],
            "rubric_id": selected.rubric.id,
            "rubric": selected.rubric,
        }
    )
    resolved_template_id = (
        selected.config.assessment_template_id or assessment_template_id
    )
    try:
        simulation_spec = build_simulation_spec(
            case=hydrated_case,
            task_family=selected_family,
            assistant_mode=assistant_mode,
            template_id_override=resolved_template_id,
        )
    except ValueError as exc:
        raise InstrumentSnapshotError(str(exc)) from exc
    rubric_payload = selected.rubric.model_dump(mode="json")
    owner_tenant_id = _rubric_owner_tenant_id(
        selected.rubric.id,
        tenant_id=tenant_id,
        content=content,
    )
    snapshot: dict[str, Any] = {
        "snapshot_version": INSTRUMENT_SNAPSHOT_VERSION,
        "assistant_persona": task_family.flow_config.assistant_persona or "legacy",
        "data_pack_contract_version": task_family.data_pack_contract_version,
        "task_family": {
            "id": str(task_family.id),
            "version": task_family.version,
            "family_version": task_family.version,
            "family_activated_at": task_family.activated_at.isoformat(),
        },
        "variant": variant.model_dump(mode="json"),
        "task_prompt": variant.prompt,
        "pack": pack_payload,
        "rubric": {
            **rubric_payload,
            "owner_tenant_id": owner_tenant_id,
            "is_global": owner_tenant_id is None,
        },
        "flow_config": task_family.flow_config.model_dump(mode="json"),
        "attempt": {
            "key": selected.config.key,
            **({"company": selected.config.company} if selected.config.company is not None else {}),
            "index": selected.index,
            "pack_variant": selected.config.pack_variant,
            "rubric_behavior": selected.config.rubric_behavior,
        },
        "case": {
            **hydrated_case.model_dump(mode="json"),
            "workspace_modes": hydrated_case.blueprint_summary.workspace_modes,
        },
        "simulation_spec": simulation_spec.model_dump(mode="json"),
        "assessment_template_id": resolved_template_id,
        "session_scoring_policy": _session_scoring_policy(session_policy),
        "generation_diagnostics": task_family.model_dump(mode="json")[
            "generation_diagnostics"
        ],
        "generation_mode": (
            str(task_family.generation_diagnostics.get("mode")).strip()
            if isinstance(task_family.generation_diagnostics, dict)
            and task_family.generation_diagnostics.get("mode") is not None
            else None
        ),
    }
    if task_family.scoring_unit is not None:
        unit = task_family.scoring_unit.model_dump(mode="json")
        snapshot["scoring_unit"] = {**unit, "unit_sha256": unit_sha256(unit)}
    return snapshot


def deck_deliverable_keys(snapshot: dict[str, Any]) -> set[str]:
    return {
        material["metadata"]["deliverable"]
        for material in snapshot.get("pack", {}).get("materials", [])
        if (material.get("metadata") or {}).get("candidate_visible") is True
        and (material.get("metadata") or {}).get("content_mode") == "deck_html_v1"
        and (material.get("metadata") or {}).get("deliverable")
    }


def reviewer_key_text_from_snapshot(snapshot: dict[str, Any]) -> str | None:
    """Return the reviewer key frozen for this session's selected attempt."""
    instrument = require_instrument_snapshot(snapshot)
    pack = instrument.get("pack")
    if not isinstance(pack, dict):
        raise InstrumentSnapshotError("session_instrument_snapshot_malformed:pack")
    materials = pack.get("materials")
    if not isinstance(materials, list):
        raise InstrumentSnapshotError(
            "session_instrument_snapshot_malformed:pack_materials"
        )

    matches: list[dict[str, Any]] = []
    for material in materials:
        if not isinstance(material, dict):
            raise InstrumentSnapshotError(
                "session_instrument_snapshot_malformed:pack_materials"
            )
        metadata = material.get("metadata")
        if not isinstance(metadata, dict):
            continue
        if metadata.get("candidate_visible") is not False:
            continue
        material_id = str(material.get("id") or "").strip().lower()
        path = str(metadata.get("path") or material.get("title") or "")
        filename = path.rsplit("/", 1)[-1].strip().lower()
        if (
            filename in {
                "facilitator_key.md",
            }
            or material_id.endswith("_facilitator_key")
        ):
            matches.append(material)

    if not matches:
        return None
    if len(matches) != 1:
        raise InstrumentSnapshotError(
            "session_instrument_snapshot_malformed:multiple_reviewer_keys"
        )
    content = matches[0].get("content")
    if not isinstance(content, str) or not content.strip():
        raise InstrumentSnapshotError(
            "session_instrument_snapshot_malformed:reviewer_key_content"
        )
    return content


def session_scoring_policy_from_snapshot(
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    instrument = require_instrument_snapshot(snapshot)
    policy = instrument.get("session_scoring_policy")
    if not isinstance(policy, dict):
        raise InstrumentSnapshotError(
            "session_instrument_snapshot_malformed:session_scoring_policy"
        )
    return deepcopy(policy)


def with_session_scoring_policy(
    snapshot: dict[str, Any],
    policy: dict[str, Any] | None,
) -> dict[str, Any]:
    """Freeze session-specific scoring knobs into a derived session snapshot."""
    instrument = deepcopy(require_instrument_snapshot(snapshot))
    instrument["session_scoring_policy"] = _session_scoring_policy(policy)
    return instrument


def rubric_from_snapshot(snapshot: dict[str, Any]) -> Rubric:
    rubric_payload = dict(require_instrument_snapshot(snapshot)["rubric"])
    rubric_payload.pop("owner_tenant_id", None)
    rubric_payload.pop("is_global", None)
    return Rubric.model_validate(rubric_payload)


def score_template_id_from_snapshot(
    snapshot: dict[str, Any],
    *,
    requested_template_id: str | None,
) -> str | None:
    """Resolve scoring template identity without allowing caller replacement."""
    instrument = require_instrument_snapshot(snapshot)
    raw_frozen = instrument.get("assessment_template_id")
    frozen = (
        raw_frozen.strip()
        if isinstance(raw_frozen, str) and raw_frozen.strip()
        else None
    )
    requested = (
        requested_template_id.strip()
        if isinstance(requested_template_id, str) and requested_template_id.strip()
        else None
    )
    if requested is not None and requested != frozen:
        raise InstrumentSnapshotError(
            "score_template_id_mismatch_frozen_instrument"
        )
    return frozen
