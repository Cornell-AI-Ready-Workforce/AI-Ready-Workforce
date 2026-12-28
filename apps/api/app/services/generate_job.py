"""Generate job adapter, lineage diagnostics, and output policies."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.models.jobs import JobRunModel
from app.schemas.task_families import NEW_FAMILY_MATERIAL_FORMATS, TaskFamilyFlowConfig
from app.services.case_blueprints import hydrate_case_blueprint
from app.services.demo_fixtures import generate_from_fixture
from app.services.generate_job_materials import (
    _materialize_generated_attempt_flow,
    html_material,
)
from app.services.generation import generate_from_authored_case
from app.services.job_errors import GENERATE_PERSIST_ERROR_PREFIXES, GENERATION_CONTENT_ERROR_PREFIXES
from app.services.memory import sync_task_family_memory
from app.repositories.runtime import case_repository, source_pack_repository
from app.services.family_content_checks import source_pack_lineage_diagnostics
from app.services.source_packs import (
    AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN,
    persist_single_attempt_instrument_pack,
    require_authored_source_pack_for_generation,
    require_source_pack_for_fixture_generation,
)


def _non_empty_string(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def _generation_lineage_diagnostics(
    *,
    case,
    job: JobRunModel,
    mode: str,
    template_id: object,
    source_pack,
    generated,
) -> dict[str, Any]:
    normalized_template_id = _non_empty_string(template_id) or _non_empty_string(case.simulator_template_id)
    diagnostics: dict[str, Any] = {
        "generation_job_id": job.id,
        "generation_mode": (
            "authored"
            if job.request_payload.get("generation_mode") == "authored"
            else mode
        ),
        "assessment_format": case.assessment_format,
        "generated_by": job.created_by,
    }
    context_pack_id = job.request_payload.get("context_pack_id") if isinstance(job.request_payload, dict) else None
    if context_pack_id is None and case.context_pack_id is not None:
        context_pack_id = str(case.context_pack_id)
    if context_pack_id is not None:
        diagnostics["context_pack_id"] = str(context_pack_id)
    if normalized_template_id is not None:
        diagnostics["template_id"] = normalized_template_id

    model_trace = generated.model_trace
    if model_trace is not None:
        trace = model_trace.model_dump(mode="json")
        provider = str(trace["provider"])
        model = str(trace["model"])
        diagnostics.update(
            {
                "model_trace": trace,
                "model_provider": provider,
                "model_id": model,
            }
        )

    if source_pack is not None:
        diagnostics.update(source_pack_lineage_diagnostics(source_pack))
    return diagnostics


def _generation_failed_step(error_code: str, error_detail: str) -> str | None:
    from app.services.jobs import ERROR_CODE_VALIDATION, JOB_TYPES

    if error_code == ERROR_CODE_VALIDATION and error_detail.startswith(GENERATE_PERSIST_ERROR_PREFIXES):
        return JOB_TYPES["generate"].steps[2]
    if error_code == ERROR_CODE_VALIDATION and error_detail.startswith(GENERATION_CONTENT_ERROR_PREFIXES):
        return JOB_TYPES["generate"].steps[1]
    return None


def _candidate_safe_generation_result(
    row: JobRunModel,
    result_payload: dict[str, Any],
) -> dict[str, Any]:
    if row.status == "completed":
        return {}
    allowed_fields = ("error_code", "last_error_code", "current_step", "failed_step")
    return {
        field: result_payload[field]
        for field in allowed_fields
        if field in result_payload
    }


def _handle_generate_case(job: JobRunModel) -> dict[str, Any]:
    from app.services.jobs import _audit_system

    case_id = UUID(job.request_payload["case_id"])
    case = case_repository.get_case(case_id)
    if case is None:
        raise RuntimeError("case_not_found")
    case = hydrate_case_blueprint(case)

    mode = str(job.request_payload.get("mode", "live")).strip().lower()
    template_id = job.request_payload.get("template_id")
    requested_source_pack_id = job.request_payload.get("source_pack_id")
    source_pack_id = UUID(str(requested_source_pack_id)) if requested_source_pack_id else None
    source_pack = None
    if template_id is None and mode == "fixture" and case.simulator_template_id:
        template_id = case.simulator_template_id
    variant_count = job.request_payload.get("variant_count")
    # Every new family records its material formats; a request without one gets the HTML default (H34).
    material_formats = (
        (job.request_payload.get("flow_config") or {}).get("material_formats") or NEW_FAMILY_MATERIAL_FORMATS
    )
    if job.request_payload.get("generation_mode") == "authored":
        if mode != "live":
            raise ValueError(
                "authored_generation_mode_invalid:live_required"
            )
        if (
            job.request_payload.get("source_pack_origin")
            != AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN
        ):
            raise ValueError("authored_source_pack_origin_invalid")
        source_pack = require_authored_source_pack_for_generation(
            case,
            job.tenant_id,
            source_pack_id,
        )
        normalized_variant_count = (
            int(variant_count) if isinstance(variant_count, int) else None
        )
        authored_flow = TaskFamilyFlowConfig.model_validate(
            job.request_payload.get("flow_config") or {}
        )
        generated = generate_from_authored_case(
            case,
            authored_content=job.request_payload.get("authored_content"),
            attempt_keys=[
                attempt.key for attempt in authored_flow.attempts
            ],
            variant_count=normalized_variant_count,
        )
        generated.task_family.generation_diagnostics.update(
            _generation_lineage_diagnostics(
                case=case,
                job=job,
                mode=mode,
                template_id=template_id,
                source_pack=source_pack,
                generated=generated,
            )
        )
    elif mode == "fixture":
        source_pack = require_source_pack_for_fixture_generation(
            case,
            job.tenant_id,
            template_id=str(template_id) if template_id is not None else None,
            source_pack_id=source_pack_id,
        )
        normalized_variant_count = (
            int(variant_count) if isinstance(variant_count, int) else None
        )
        generated = generate_from_fixture(
            case,
            template_id=str(template_id) if template_id is not None else None,
            variant_count=normalized_variant_count,
        )
        generated.task_family.generation_diagnostics.update(
            _generation_lineage_diagnostics(
                case=case,
                job=job,
                mode=mode,
                template_id=template_id,
                source_pack=source_pack,
                generated=generated,
            )
        )
    else:
        # The model mode is retired (L514, L780). A job queued before the removal ends here, without a retry.
        raise ValueError("generation_model_mode_retired")

    if source_pack is None:
        creates_pack = generated.task_family.flow_config.attempts[0].source_pack_id is None
        bound_family, source_pack = persist_single_attempt_instrument_pack(
            task_family=generated.task_family,
            tenant_id=job.tenant_id,
            title=case.title,
            approved_by=job.created_by,
        )
        if creates_pack:
            # The fresh pack's task brief follows the family's material formats (H34).
            source_pack = source_pack.model_copy(
                update={"materials": [html_material(material) for material in source_pack.materials]})
            source_pack_repository.save_pack(source_pack)
        generated = generated.model_copy(update={"task_family": bound_family})

    if isinstance(job.request_payload.get("flow_config"), dict):
        if source_pack is None:
            raise ValueError("generated_flow_source_pack_missing")
        generated = _materialize_generated_attempt_flow(
            job=job,
            generated=generated,
            baseline_pack=source_pack,
            material_formats=material_formats,
        )
    # A family generated without a request flow config scores with steps_v1, the TaskFamily default. No API gives
    # it a scoring unit, so validate, publication and activation refuse it with scoring_unit_required
    # (scoring_unit_checks.require_live_scoring).

    if generated.task_family.flow_config.material_formats is None:
        generated.task_family = generated.task_family.model_copy(update={
            "flow_config": generated.task_family.flow_config.model_copy(update={"material_formats": material_formats}),
        })
    case_repository.save_task_family(generated.task_family)
    case_repository.save_rubric(generated.rubric, owner_tenant_id=job.tenant_id)
    if job.request_payload.get("generation_mode") != "authored":
        sync_task_family_memory(generated.task_family.id)

    _audit_system(
        job.tenant_id,
        "generate",
        "case",
        str(case_id),
        {
            "task_family_id": str(generated.task_family.id),
            "mode": mode,
            "template_id": template_id,
            "variant_count": variant_count,
        },
    )
    return generated.model_dump(mode="json")
