from __future__ import annotations

from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import HTTPException, status
from sqlalchemy import select

from app.core.security import UserContext
from app.db.router import (
    get_session_for_tenant,
)
from app.models.assessments import (
    AssessmentParticipantModel,
)
from app.models.email import (
    EmailDeliveryModel,
)
from app.models.jobs import (
    JobRunModel,
)

from app.schemas.assessments import (
    AssessmentInviteBatchResponse,
    AssessmentInviteBatchResult,
)
from app.schemas.email import (
    EmailDelivery,
)
from app.schemas.score_protocols import ScoringProtocolRetiredError
from app.services.job_errors import job_error_detail
from app.services.assessment_invites import (
    InviteDeliveryConfig,
    InviteDeliveryConfigError,
    build_invite_message,
    email_provider_audit_label,
    ensure_invite_delivery_routing_supported,
)
from app.services.assessment_launch_insert import require_launchable_family
from app.services.assessment_runs_protocol import _task_family_for_run
from app.services.assessment_launch_tokens import (
    ASSESSMENT_LAUNCH_TOKEN_PLACEHOLDER,
    derive_assessment_launch_token,
)
from app.services.email_deliveries import (
    email_delivery_from_model,
    enqueue_email_delivery,
    log_email_delivery_submitted,
)
from app.services.email_staging import build_email_delivery, stage_email_deliveries
from app.services.email_operator_errors import (
    PUBLIC_EMAIL_MESSAGE_RENDER_FAILURE_DETAIL,
    log_email_message_render_failure,
)
from app.services.email_templates import EmailTemplateError
from app.services.org_directory import get_organization
from app.repositories.store import store
from app.core.assessment_runs_common import (
    _now,
    logger,
)
from app.services.assessment_runs_records import (
    _AssessmentRunClosedDuringMutationError,
    _get_run_payload,
    _lock_active_run_row,
    _update_active_participant,
)
from app.services.assessment_runs_tokens import (
    _hash_token,
    _launch_expires_at,
)


def _assessment_batch_delivery_id(
    *,
    tenant_id: str,
    run_id: UUID,
    participant_id: str,
) -> UUID:
    return uuid5(
        NAMESPACE_URL,
        (
            f"aiw://{tenant_id}/assessment-runs/{run_id}/participants/"
            f"{participant_id}/invite-delivery"
        ),
    )


def send_assessment_run_invites(
    *,
    run_id: UUID,
    user: UserContext,
    request_id: str,
) -> AssessmentInviteBatchResponse:
    tenant_id = user.tenant_id
    delivery_views: list[EmailDelivery] = []
    results: list[AssessmentInviteBatchResult] = []

    try:
        # Before any token rotates or invite queues: launch of an unlaunched participant checks the family.
        require_launchable_family(_task_family_for_run(_get_run_payload(run_id, tenant_id=tenant_id),
                                                       tenant_id=tenant_id))
        delivery_config = InviteDeliveryConfig.from_settings()
        ensure_invite_delivery_routing_supported(
            tenant_id,
            delivery_config.provider,
        )
        organization_name = get_organization(tenant_id).name
        with get_session_for_tenant(tenant_id) as db:
            try:
                _lock_active_run_row(
                    db,
                    run_id=run_id,
                    tenant_id=tenant_id,
                )
            except _AssessmentRunClosedDuringMutationError as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="assessment run is closed",
                ) from exc

            in_run = select(AssessmentParticipantModel).where(
                AssessmentParticipantModel.organization_id == tenant_id,
                AssessmentParticipantModel.run_id == str(run_id),
                AssessmentParticipantModel.is_preview.is_(False),
            )
            # A submission locks the tenant's dispatch summary, then its launched participant. This send locks
            # the summary last, so a lock on a launched row would deadlock with that submission. Keep this
            # order: a participant who launches while the first read waits then appears in the second.
            unlaunched = db.scalars(in_run.where(AssessmentParticipantModel.session_id.is_(None)).with_for_update()).all()
            launched = db.scalars(in_run.where(AssessmentParticipantModel.session_id.is_not(None))).all()
            participants = sorted([*unlaunched, *launched], key=lambda row: (row.created_at, row.id))
            participant_ids = [
                participant.id for participant in participants
            ]
            existing_delivery_participant_ids = (
                set(
                    db.scalars(
                        select(
                            EmailDeliveryModel.assessment_participant_id
                        ).where(
                            EmailDeliveryModel.tenant_id == tenant_id,
                            EmailDeliveryModel.kind == "assessment_invite",
                            EmailDeliveryModel.assessment_participant_id.in_(
                                participant_ids
                            ),
                        )
                    ).all()
                )
                if participant_ids
                else set()
            )

            staged: list[tuple[JobRunModel, EmailDeliveryModel]] = []
            for participant in participants:
                result_fields = {
                    "participant_id": UUID(participant.id),
                    "participant_label": participant.participant_label,
                    "participant_email": participant.participant_email,
                }
                if (
                    participant.id
                    in existing_delivery_participant_ids
                ):
                    results.append(
                        AssessmentInviteBatchResult(
                            **result_fields,
                            outcome="skipped",
                            reason="existing_delivery",
                            detail=(
                                "Participant already has an invite delivery; "
                                "use the per-participant recovery action if a "
                                "new send is needed."
                            ),
                        )
                    )
                    continue
                if participant.revoked_at is not None:
                    results.append(
                        AssessmentInviteBatchResult(
                            **result_fields,
                            outcome="failed",
                            reason="participant_revoked",
                            detail=(
                                "Participant invite cannot be queued because "
                                "access was revoked."
                            ),
                        )
                    )
                    continue
                if participant.session_id is not None:
                    results.append(
                        AssessmentInviteBatchResult(
                            **result_fields,
                            outcome="failed",
                            reason="assessment_already_launched",
                            detail=(
                                "Participant invite cannot be queued because "
                                "the assessment was already launched."
                            ),
                        )
                    )
                    continue

                delivery_id = _assessment_batch_delivery_id(
                    tenant_id=tenant_id,
                    run_id=run_id,
                    participant_id=participant.id,
                )
                token = derive_assessment_launch_token(
                    participant_id=UUID(participant.id),
                    delivery_id=delivery_id,
                )
                token_hash = _hash_token(token)
                now = _now()
                expires_at = _launch_expires_at(now)
                try:
                    message = build_invite_message(
                        config=delivery_config,
                        participant_label=participant.participant_label,
                        participant_email=participant.participant_email,
                        relative_start_url=(
                            "/assessment/start?token="
                            f"{ASSESSMENT_LAUNCH_TOKEN_PLACEHOLDER}"
                        ),
                        organization_name=organization_name,
                        expires_at=expires_at,
                    )
                except EmailTemplateError as exc:
                    log_email_message_render_failure(
                        exc,
                        tenant_id=tenant_id,
                        operation="send_invite_batch",
                        resource_type="assessment_participant",
                        resource_id=participant.id,
                    )
                    results.append(
                        AssessmentInviteBatchResult(
                            **result_fields,
                            outcome="failed",
                            reason="message_render_failed",
                            detail=PUBLIC_EMAIL_MESSAGE_RENDER_FAILURE_DETAIL,
                        )
                    )
                    continue

                participant.launch_token_hash = token_hash
                participant.launch_expires_at = expires_at
                participant.launch_metadata = {
                    **(participant.launch_metadata or {}),
                    "expired_at": None,
                }
                participant.updated_at = now
                job, delivery = build_email_delivery(
                    user=user,
                    kind="assessment_invite",
                    assessment_participant_id=UUID(participant.id),
                    recipient_email=message.recipient_email,
                    subject=message.subject,
                    html_body=message.html_body,
                    text_body=message.text_body,
                    reserved_token_hash=token_hash,
                    reserved_token_expires_at=expires_at,
                    delivery_id=delivery_id,
                    job_id=uuid5(delivery_id, "send_email"),
                )
                staged.append((job, delivery))
                delivery_view = email_delivery_from_model(delivery)
                delivery_views.append(delivery_view)
                results.append(
                    AssessmentInviteBatchResult(
                        **result_fields,
                        outcome="queued",
                        delivery=delivery_view,
                    )
                )

            stage_email_deliveries(db, staged)
            db.commit()
    # A retired family is a refusal (409 from the app handler), not a delivery failure to log, audit and retry.
    except (HTTPException, InviteDeliveryConfigError, ScoringProtocolRetiredError):
        raise
    except Exception as exc:
        logger.exception("assessment_invite_batch_failed: %s", job_error_detail(exc))
        from app.repositories.audit import audit

        try:
            audit(
                user,
                "send_invite_batch_failed",
                "assessment_run",
                str(run_id),
                {
                    "provider": email_provider_audit_label(),
                    "error_class": type(exc).__name__,
                },
            )
        except Exception as audit_exc:
            logger.exception(
                "assessment_invite_batch_failure_audit_failed: %s",
                job_error_detail(audit_exc),
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "No batch invites were queued and no participant links were "
                "rotated because email queueing failed atomically. Retry the "
                "batch."
            ),
        ) from exc

    for delivery in delivery_views:
        log_email_delivery_submitted(delivery)
    return AssessmentInviteBatchResponse(
        run_id=run_id,
        request_id=request_id,
        queued_count=sum(
            result.outcome == "queued" for result in results
        ),
        skipped_count=sum(
            result.outcome == "skipped" for result in results
        ),
        failed_count=sum(
            result.outcome == "failed" for result in results
        ),
        results=results,
    )


def send_assessment_invite(
    *,
    participant_id: UUID,
    user: UserContext,
) -> EmailDelivery:
    tenant_id = user.tenant_id
    payload = store.assessment_participants.get(participant_id)
    if payload is None or payload["organization_id"] != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="assessment participant not found",
        )
    if payload.get("revoked_at"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="assessment participant is revoked",
        )
    if payload.get("session_id"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="assessment session already launched",
        )
    # No session yet, so a launch would make one and check the family first. The row keeps its run's family
    # id (a preview keeps its own).
    require_launchable_family(_task_family_for_run(payload, tenant_id=tenant_id))

    delivery_config = InviteDeliveryConfig.from_settings()
    ensure_invite_delivery_routing_supported(
        tenant_id,
        delivery_config.provider,
    )
    delivery_id = uuid4()
    token = derive_assessment_launch_token(
        participant_id=participant_id,
        delivery_id=delivery_id,
    )
    token_hash = _hash_token(token)
    now = _now()
    expires_at = _launch_expires_at(now)
    relative_start_url = (
        "/assessment/start?token="
        f"{ASSESSMENT_LAUNCH_TOKEN_PLACEHOLDER}"
    )
    message = build_invite_message(
        config=delivery_config,
        participant_label=str(payload["participant_label"]),
        participant_email=str(payload["participant_email"]),
        relative_start_url=relative_start_url,
        organization_name=get_organization(tenant_id).name,
        expires_at=expires_at,
    )
    reserved, changed = _update_active_participant(
        participant_id,
        tenant_id=tenant_id,
        expected_token_hash=str(payload["launch_token_hash"]),
        expected_session_id=None,
        updates={
            "launch_token_hash": token_hash,
            "launch_expires_at": expires_at,
            "launch_metadata": {
                **(payload.get("launch_metadata") or {}),
                "expired_at": None,
            },
            "updated_at": now,
        },
    )
    if not changed:
        if reserved is not None and reserved.get("revoked_at"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="assessment participant is revoked",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="assessment participant link state changed",
        )
    assert reserved is not None
    if reserved["participant_email"] != payload["participant_email"]:
        raise RuntimeError(
            "assessment participant email changed during invite reservation"
        )
    try:
        return enqueue_email_delivery(
            user=user,
            kind="assessment_invite",
            assessment_participant_id=participant_id,
            recipient_email=message.recipient_email,
            subject=message.subject,
            html_body=message.html_body,
            text_body=message.text_body,
            reserved_token_hash=token_hash,
            reserved_token_expires_at=expires_at,
            delivery_id=delivery_id,
        )
    except ValueError:
        raise
    except Exception as exc:
        from app.repositories.audit import audit

        try:
            audit(
                user,
                "send_invite_failed",
                "assessment_participant",
                str(participant_id),
                {
                    "provider": delivery_config.provider,
                    "error_class": "enqueue_failed",
                },
            )
        except Exception as audit_exc:
            logger.exception(
                "assessment_invite_enqueue_failure_audit_failed: %s",
                job_error_detail(audit_exc),
            )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "The invite link was regenerated and the previously "
                "distributed link was invalidated, but email queueing "
                "failed. Retry the send."
            ),
        ) from exc
