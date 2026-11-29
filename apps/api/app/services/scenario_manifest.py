"""Authored manifest and material checks shared by the scripts and scenario bundles."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any
from uuid import UUID

from app.schemas.intake import BusinessContextPack
from app.schemas.task_families import NewTaskFamilyFlowConfig, TaskFamilyFlowConfig
from app.services.case_blueprints import compile_case_blueprint
from app.services.generation import validate_authored_content_structure
from app.services.generator_intake import build_intake_case


REQUIRED_MANIFEST_KEYS = {
    "name",
    "role_focus",
    "role_context",
    "job_description",
    "core_task_description",
    "materials_hints",
    "constraints",
    "variant_intent",
    "flow_config",
    "materials_dir",
    "publish_template",
}


def build_intake_payload(manifest: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": manifest["name"],
        "role_focus": manifest["role_focus"],
        "role_context": manifest["role_context"],
        "job_description": manifest["job_description"],
        "core_task_description": manifest[
            "core_task_description"
        ],
        "materials_hints": [
            {"name": item["name"], "hint": item["hint"]}
            for item in manifest["materials_hints"]
        ],
        "examples": manifest.get("examples", []),
        "constraints": manifest["constraints"],
    }


def build_draft_payload(manifest: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "variant_count": manifest["variant_intent"]["variant_count"],
        "flow_config": manifest["flow_config"],
    }
    for key in (
        "model_override",
        "reasoning_effort",
        "thinking_budget_tokens",
    ):
        if key in manifest:
            payload[key] = manifest[key]
    if manifest.get("generation_mode") == "authored":
        payload["generation_mode"] = "authored"
        payload["authored_content"] = manifest["authored_content"]
    return payload


def _authored_allowed_skills(payload: dict[str, Any]) -> list[str] | None:
    pack = BusinessContextPack(
        tenant_id="org_manifest-validation",
        **build_intake_payload(payload),
    )
    case = build_intake_case(pack, source_pack_id=UUID(int=0))
    blueprint = compile_case_blueprint(case)
    if blueprint.validation_errors:
        raise ValueError("; ".join(blueprint.validation_errors))
    return blueprint.skill_plan


def validate_manifest_mapping(payload: dict[str, Any], *, stored_flow: bool = False) -> TaskFamilyFlowConfig:
    """Check a parsed manifest mapping; file and folder checks stay with the caller."""
    missing = sorted(REQUIRED_MANIFEST_KEYS - payload.keys())
    if missing:
        raise ValueError(
            "manifest missing required keys: " + ", ".join(missing)
        )
    variant_intent = payload.get("variant_intent")
    if not isinstance(variant_intent, dict):
        raise ValueError("manifest variant_intent must be a mapping")
    count = variant_intent.get("variant_count")
    generation_mode = payload.get("generation_mode", "model")
    if (
        not isinstance(generation_mode, str)
        or generation_mode not in {"model", "authored"}
    ):
        raise ValueError(
            "manifest generation_mode must be 'model' or 'authored'"
        )
    minimum_variant_count = 1 if generation_mode == "authored" else 5
    if (
        not isinstance(count, int)
        or not minimum_variant_count <= count <= 20
    ):
        raise ValueError(
            "manifest variant_intent.variant_count must be an integer from "
            f"{minimum_variant_count} to 20 for generation_mode {generation_mode}"
        )
    if not isinstance(payload.get("flow_config"), dict):
        raise ValueError("manifest flow_config must be a mapping")
    authored_content = payload.get("authored_content")
    if generation_mode == "authored":
        if authored_content is None:
            raise ValueError(
                "manifest authored_content is required when generation_mode is authored"
            )
    elif authored_content is not None:
        raise ValueError(
            "manifest authored_content requires generation_mode: authored"
        )
    materials_hints = payload.get("materials_hints")
    if not isinstance(materials_hints, list) or any(
        not isinstance(item, dict)
        or not isinstance(item.get("name"), str)
        or not item["name"].strip()
        or not isinstance(item.get("hint"), str)
        or not item["hint"].strip()
        or (
            "attempt" in item
            and (
                not isinstance(item.get("attempt"), str)
                or not item["attempt"].strip()
            )
        )
        for item in materials_hints
    ):
        raise ValueError(
            "manifest materials_hints must be mappings with non-empty name and hint; "
            "attempt must be a non-empty string when present"
        )
    raw_names = [item["name"] for item in materials_hints]
    names = [name.strip() for name in raw_names]
    if any(
        Path(name).name != name
        or any(character.isspace() for character in raw_name)
        or "." not in name
        or not name.rsplit(".", 1)[0]
        or not name.rsplit(".", 1)[1]
        for raw_name, name in zip(raw_names, names, strict=True)
    ):
        raise ValueError(
            "manifest materials_hints names must be basenames with extensions "
            "and no whitespace"
        )
    flow_config = payload["flow_config"]
    attempts = flow_config.get("attempts")
    if not isinstance(attempts, list) or any(
        not isinstance(attempt, dict)
        or not isinstance(attempt.get("key"), str)
        or not attempt["key"].strip()
        for attempt in attempts
    ):
        raise ValueError("manifest flow_config.attempts must declare non-empty keys")
    flow_model = TaskFamilyFlowConfig if stored_flow else NewTaskFamilyFlowConfig
    if stored_flow:
        # Reverted bundle manifests keep authoring defaults; only stored family rows use the older read defaults.
        flow_config = {**{name: NewTaskFamilyFlowConfig.model_fields[name].default
                          for name in ("scoring_protocol", "allow_single_attempt")}, **flow_config}
    resolved_flow = flow_model.model_validate(flow_config)
    attempt_keys = manifest_attempt_keys(payload)
    declared_attempt_keys = set(attempt_keys)
    for item in materials_hints:
        attempt_scope = item.get("attempt")
        if attempt_scope is not None and attempt_scope.strip() not in declared_attempt_keys:
            raise ValueError(
                "manifest materials_hints attempt is not declared: "
                f"{attempt_scope.strip()}"
            )
    if generation_mode == "authored":
        validate_authored_content_structure(
            authored_content,
            attempt_keys=attempt_keys,
            variant_count=count,
            allowed_skills=_authored_allowed_skills(payload),
        )
    materials_dir = payload.get("materials_dir")
    if not isinstance(materials_dir, str) or not materials_dir.strip():
        raise ValueError("manifest materials_dir must be a non-empty path")
    return resolved_flow


def manifest_attempt_keys(payload: dict[str, Any]) -> list[str]:
    return [attempt["key"].strip() for attempt in payload["flow_config"]["attempts"]]


def check_material_hint_names(
    payload: dict[str, Any],
    available_names_by_attempt: Mapping[str, set[str]],
) -> None:
    """Every hinted material name must exist, by lower-case basename, in its attempts."""
    attempt_keys = manifest_attempt_keys(payload)
    for item in payload["materials_hints"]:
        name = item["name"].strip()
        target_attempts = (
            [item["attempt"].strip()]
            if item.get("attempt") is not None
            else attempt_keys
        )
        for attempt_key in target_attempts:
            if name.lower() not in available_names_by_attempt[attempt_key]:
                raise ValueError(
                    f"manifest material name not found: {name} "
                    f"(attempt: {attempt_key})"
                )
