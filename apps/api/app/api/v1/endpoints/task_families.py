from datetime import datetime, timezone
from uuid import UUID, uuid4
from app.services.task_family_access import _case_for_task_family, _get_task_family_for_tenant

from app.content.material_retirement import refuse_retired_materials

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.assessments import (
    AssessmentLaunchResponse,
)
from app.schemas.task_families import (
    DataPackValidationAttemptReport,
    DataPackValidationReport,
    TaskFamily,
    TaskFamilyActivationRequest,
    TaskFamilyLifecycleUpdateRequest,
    TaskFamilyPublishRequest,
    TaskFamilyReviewRequest,
    task_family_row,
)
from app.schemas.jobs import (
    JobAccepted,
)
from app.schemas.audit import (
    AuditLog,
)
from app.schemas.contracts import (
    TaskQualitySignal,
)
from app.repositories.audit import audit
from app.repositories.family_content import FamilyContent, load_family_content
from app.services.family_content_checks import check_instrument, open_runs_blocking, reuse_variant_ids
from app.repositories.store import store
from app.services.data_pack_validation import (
    DATA_PACK_CONTRACT_VERSION,
    DataPackValidationError,
    validate_data_pack,
)
from app.services.jobs import submit_job
from app.services.generation import (
    generate_from_authored_case,
)
from app.services.memory import sync_task_family_memory
from app.services.assessment_runs_lifecycle import create_assessment_preview_session
from app.repositories.runtime import case_repository
from app.services.task_quality import get_task_quality
from app.services.family_publication import validated_publication
from app.services.scenario_bundle_rules import reject_bundle_managed

router = APIRouter(prefix="/v1/task-families", tags=["task-families"])






@router.get("", response_model=dict[str, list[TaskFamily]])
def list_task_families(
    limit: int | None = Query(default=None, ge=1, le=500),
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> dict[str, list[TaskFamily]]:
    items = case_repository.list_task_families(user.tenant_id, limit=limit)
    return {"items": items}


@router.get("/{task_family_id}", response_model=TaskFamily)
def get_task_family(
    task_family_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> TaskFamily:
    return _get_task_family_for_tenant(task_family_id, user.tenant_id)


@router.post(
    "/{task_family_id}/preview-session",
    response_model=AssessmentLaunchResponse,
    status_code=status.HTTP_201_CREATED,
)
def preview_task_family(
    task_family_id: UUID,
    user: UserContext = Depends(
        require_roles(
            "admin",
            "hiring_manager",
            "hiring_specialist",
            "developer",
        )
    ),
) -> AssessmentLaunchResponse:
    launch = create_assessment_preview_session(
        task_family_id=task_family_id,
        tenant_id=user.tenant_id,
    )
    audit(
        user,
        "create",
        "assessment_preview_session",
        str(launch.session_id),
        {
            "task_family_id": str(task_family_id),
            "participant_id": str(launch.participant_id),
        },
    )
    return launch


@router.post(
    "/{task_family_id}/data-pack/validate",
    response_model=DataPackValidationReport,
)
def validate_task_family_data_pack(
    task_family_id: UUID,
    user: UserContext = Depends(
        require_roles(
            "admin",
            "hiring_manager",
            "hiring_specialist",
            "developer",
        )
    ),
) -> DataPackValidationReport:
    task_family = _get_task_family_for_tenant(task_family_id, user.tenant_id)
    try:
        resolved = validate_data_pack(task_family, tenant_id=user.tenant_id, catalog_quotes=True)
    except DataPackValidationError as exc:
        report = DataPackValidationReport(
            valid=False,
            contract_version=DATA_PACK_CONTRACT_VERSION,
            error=str(exc),
        )
    else:
        report = DataPackValidationReport(
            valid=True,
            contract_version=DATA_PACK_CONTRACT_VERSION,
            attempts=[
                DataPackValidationAttemptReport(
                    key=attempt.config.key,
                    pack_variant=attempt.config.pack_variant,
                    task_variant_id=attempt.variant.id,
                    source_pack_id=(
                        attempt.source_pack.id
                        if attempt.source_pack is not None
                        else None
                    ),
                    rubric_id=attempt.rubric.id,
                )
                for attempt in resolved
            ],
        )
    audit(
        user,
        "validate",
        "task_family_data_pack",
        str(task_family_id),
        {"valid": report.valid, "error": report.error},
    )
    return report


@router.post("/{task_family_id}/activate", response_model=TaskFamily)
def activate_published_task_family(
    task_family_id: UUID,
    payload: TaskFamilyActivationRequest,
    user: UserContext = Depends(require_roles("admin")),
) -> TaskFamily:
    with store._tenant_session_factory() as db:
        current = load_family_content(
            store, db, task_family_id, tenant_id=user.tenant_id, for_update=True,
        )
        if current is None:
            raise HTTPException(status_code=404, detail="Task family not found")
        existing = current.family
        reject_bundle_managed(existing.generation_diagnostics, user.tenant_id)
        if existing.status != "published":
            raise HTTPException(status_code=409, detail="Only published task families can be activated")
        if existing.generation_diagnostics.get("generation_mode") != "authored":
            raise HTTPException(status_code=409, detail="Published family activation requires authored generation provenance")
        try:
            attempt_keys = [attempt.key for attempt in payload.flow_config.attempts]
            if set(payload.source_packs) != set(attempt_keys):
                raise ValueError("activation_source_pack_attempts_mismatch")
            # A published family keeps its material formats (H5, H34); no value means as authored.
            stored_formats = existing.flow_config.material_formats
            declared_formats = payload.flow_config.material_formats
            if declared_formats not in {None, stored_formats or "as_authored"}:
                raise ValueError(f"material_formats_changed:{stored_formats or 'as_authored'}:{declared_formats}")
            existing_attempts = {attempt.key: attempt for attempt in existing.flow_config.attempts}
            blocking_ids = open_runs_blocking(db, user.tenant_id, task_family_id, attempt_keys)
            if blocking_ids:
                raise HTTPException(status_code=409,
                    detail="activation_attempts_referenced_by_open_runs:" + ",".join(blocking_ids))
            old_rubric = current.rubrics.get(existing.rubric_id)
            if old_rubric is None or old_rubric.get("owner_tenant_id") not in {None, user.tenant_id}:
                raise ValueError("activation_rubric_not_found_for_tenant")
            if old_rubric.get("owner_tenant_id") is None:
                # A global rubric is shared by every tenant; activation must not rewrite or re-own it.
                raise ValueError("activation_rubric_global")
            generated = generate_from_authored_case(
                current.case, authored_content=payload.authored_content,
                attempt_keys=attempt_keys, variant_count=payload.variant_count,
            )
            variants, attempt_variant_ids = reuse_variant_ids(existing.variants, generated.task_family)
            rubric = generated.rubric.model_copy(update={"id": existing.rubric_id})
            rubric_payload = {**rubric.model_dump(mode="json"), "owner_tenant_id": user.tenant_id}
            rubrics = {rubric.id: rubric_payload}
            now = datetime.now(timezone.utc)
            packs = {}
            attempts = []
            for attempt in payload.flow_config.attempts:
                previous_attempt = existing_attempts.get(attempt.key)
                pack_id = (previous_attempt or existing.flow_config.attempts[0]).source_pack_id
                pack = current.packs.get(pack_id)
                if pack is None or pack.tenant_id != user.tenant_id:
                    raise ValueError(f"flow_config_required_source_pack_not_found:{attempt.key}")
                if previous_attempt is None:
                    pack = pack.model_copy(update={"id": uuid4(), "created_at": now})
                if attempt.source_pack_id not in {None, pack.id}:
                    raise ValueError(f"activation_component_id_mismatch:{attempt.key}")
                attempt_rubric_id = attempt.rubric_id
                if attempt_rubric_id is None and attempt.rubric_behavior == "swapped":
                    if (previous_attempt is not None and previous_attempt.rubric_behavior == "swapped"
                            and previous_attempt.rubric_id != rubric.id):
                        attempt_rubric_id = previous_attempt.rubric_id
                    if attempt_rubric_id is None:
                        raise ValueError(f"activation_swapped_rubric_required:{attempt.key}")
                if attempt.rubric_behavior == "swapped" and attempt_rubric_id == rubric.id:
                    raise ValueError(f"swapped_rubric_equals_family_rubric:{attempt.key}")
                if attempt_rubric_id not in {None, rubric.id}:
                    if attempt.rubric_behavior != "swapped":
                        raise ValueError(f"activation_component_id_mismatch:{attempt.key}")
                    attempt_rubric = store.rubrics.get_in_session(db, attempt_rubric_id)
                    if attempt_rubric is None or attempt_rubric.get("owner_tenant_id") != user.tenant_id:
                        raise ValueError(f"activation_attempt_rubric_not_found_for_tenant:{attempt.key}")
                    rubrics[attempt_rubric_id] = attempt_rubric
                if pack.status == "deprecated":
                    raise ValueError(f"source_pack_deprecated:{attempt.key}")
                materials = payload.source_packs[attempt.key]
                refuse_retired_materials(materials, f"materials/{attempt.key}")
                if not materials:
                    raise ValueError(f"source_pack_materials_required:{attempt.key}")
                if pack.permissions.get("allowed_for_generation") is not True:
                    raise ValueError(f"source_pack_generation_not_allowed:{attempt.key}")
                if pack.retention_ttl_days is None:
                    raise ValueError(f"source_pack_retention_ttl_required:{attempt.key}")
                packs[pack.id] = pack.model_copy(update={
                    "materials": materials, "status": "approved", "review_note": payload.review_note,
                    "approved_by": user.user_id, "approved_at": now, "updated_at": now,
                    "permissions": {**pack.permissions, "source_pack_variant": attempt.pack_variant},
                })
                attempts.append(attempt.model_copy(update={
                    "task_variant_id": UUID(attempt_variant_ids[attempt.key][0]),
                    "source_pack_id": pack.id,
                    "rubric_id": attempt_rubric_id,
                }))
            replacement = existing.model_copy(update={
                "variants": variants, "rubric": rubric,
                "version": existing.version + 1, "activated_at": now,
                "flow_config": payload.flow_config.model_copy(
                    update={"attempts": attempts, "material_formats": stored_formats}),
                "generation_diagnostics": {
                    **existing.generation_diagnostics,
                    "authored_attempt_variant_ids": attempt_variant_ids,
                    "content_synced_by": user.user_id, "content_synced_at": now.isoformat(),
                },
            })
            prospective = FamilyContent(replacement, current.case, packs, rubrics)
            check_instrument(replacement, tenant_id=user.tenant_id, content=prospective)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        store.rubrics.set_in_session(db, rubric.id, rubric_payload)
        store.task_families.set_in_session(db, replacement.id, task_family_row(replacement))
        for pack in packs.values():
            store.source_packs.set_in_session(db, pack.id, pack.model_dump(mode="json"))
        entry = AuditLog(tenant_id=user.tenant_id, actor_role=user.role,
            action="activate", resource_type="task_family", resource_id=str(task_family_id),
            metadata={"activated_by": user.user_id, "variant_count": len(variants),
                "version": replacement.version, "activated_at": now.isoformat(),
                "source_pack_ids": [str(pack_id) for pack_id in packs]})
        store.audit_logs.append_in_session(db, entry.model_dump(mode="json"))
        db.commit()
    return replacement


@router.post("/{task_family_id}/review", response_model=TaskFamily)
def review_task_family(
    task_family_id: UUID,
    payload: TaskFamilyReviewRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> TaskFamily:
    family = _get_task_family_for_tenant(task_family_id, user.tenant_id)
    existing = family.model_dump(mode="json")
    reject_bundle_managed(existing.get("generation_diagnostics"), user.tenant_id)
    current_status = existing.get("status", "generated")

    if current_status == "published":
        raise HTTPException(status_code=400, detail="Published task family cannot be re-reviewed")

    decision = payload.decision.strip().lower()
    if decision == "approve":
        next_status = "approved"
        next_lifecycle_status = "approved"
    elif decision == "request_changes":
        next_status = "review_changes_requested"
        next_lifecycle_status = "under_review"
    else:
        raise HTTPException(status_code=400, detail="Invalid review decision")

    reviewed_at = datetime.now(timezone.utc).isoformat()
    generation_diagnostics = {
        **(existing.get("generation_diagnostics") or {}),
        "review_decision": decision,
        "review_note": payload.review_note,
        "reviewed_by": user.user_id,
        "reviewed_at": reviewed_at,
    }
    merged = {
        **existing,
        # model_dump leaves the scoring unit out; carry it so the save keeps it.
        "scoring_unit": family.scoring_unit,
        "status": next_status,
        "template_lifecycle_status": next_lifecycle_status,
        "generation_diagnostics": generation_diagnostics,
    }
    task_family = TaskFamily.model_validate(merged)
    case_repository.save_task_family(task_family)
    audit(
        user,
        "review",
        "task_family",
        str(task_family_id),
        {"decision": decision, "review_note": payload.review_note},
    )
    return task_family


@router.post("/{task_family_id}/publish", response_model=TaskFamily)
def publish_task_family(
    task_family_id: UUID,
    payload: TaskFamilyPublishRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> TaskFamily:
    existing_task_family = _get_task_family_for_tenant(task_family_id, user.tenant_id)
    reject_bundle_managed(existing_task_family.generation_diagnostics, user.tenant_id)
    case_payload = _case_for_task_family(existing_task_family)
    existing = existing_task_family.model_dump(mode="json")
    if existing.get("status") != "approved":
        raise HTTPException(status_code=400, detail="Task family must be approved before publish")
    task_family = validated_publication(existing_task_family, case_payload, payload)
    case_repository.save_task_family(task_family)
    sync_task_family_memory(task_family.id)
    audit(
        user,
        "publish",
        "task_family",
        str(task_family_id),
        {
            "approver_note": payload.approver_note,
            "validity_gate": "approved",
            "governance_gate": "locked",
        },
    )
    return task_family


@router.post("/{task_family_id}/lifecycle", response_model=TaskFamily)
def update_task_family_lifecycle(
    task_family_id: UUID,
    payload: TaskFamilyLifecycleUpdateRequest,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist")),
) -> TaskFamily:
    if not payload.change_reason.strip():
        raise HTTPException(status_code=400, detail="Lifecycle change reason is required")

    with store._tenant_session_factory() as db:
        current = load_family_content(
            store, db, task_family_id, tenant_id=user.tenant_id, for_update=True,
        )
        if current is None:
            raise HTTPException(status_code=404, detail="Task family not found")
        existing = current.family
        reject_bundle_managed(existing.generation_diagnostics, user.tenant_id)
        next_status = payload.template_lifecycle_status
        if next_status in {"active", "published"} and existing.status != "published":
            raise HTTPException(status_code=400, detail="Only published task families can be activated")
        if next_status == "archived" and existing.template_lifecycle_status != "deprecated":
            raise HTTPException(status_code=400, detail="Task family must be deprecated before archive")

        task_family = existing.model_copy(update={"template_lifecycle_status": next_status})
        store.task_families.set_in_session(db, task_family_id, {"template_lifecycle_status": next_status})
        entry = AuditLog(tenant_id=user.tenant_id, actor_role=user.role,
            action="update", resource_type="task_family_lifecycle", resource_id=str(task_family_id),
            metadata={"template_lifecycle_status": next_status, "change_reason": payload.change_reason})
        store.audit_logs.append_in_session(db, entry.model_dump(mode="json"))
        db.commit()
    return task_family


@router.post("/{task_family_id}/quality/evaluate", response_model=JobAccepted, status_code=status.HTTP_202_ACCEPTED)
def evaluate_task_family_quality(
    task_family_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> JobAccepted:
    if idempotency_key is None or not idempotency_key.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing Idempotency-Key header")

    _get_task_family_for_tenant(task_family_id, user.tenant_id)
    accepted = submit_job(
        job_type="quality_evaluate",
        target_type="task_family",
        target_id=task_family_id,
        user=user,
        request_payload={"task_family_id": str(task_family_id), "evaluated_by_role": user.role},
        idempotency_key=idempotency_key,
    )
    audit(user, "submit_job", "task_family_quality", str(task_family_id), {"job_id": str(accepted.job_id)})
    return accepted


@router.get("/{task_family_id}/quality", response_model=TaskQualitySignal)
def get_task_family_quality(
    task_family_id: UUID,
    user: UserContext = Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
) -> TaskQualitySignal:
    _get_task_family_for_tenant(task_family_id, user.tenant_id)
    signal = get_task_quality(task_family_id)
    if signal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task quality signal not found")
    return signal
