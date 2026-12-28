"""Internal testing fixtures for review, operator spend, delivery and export checks."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import io
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select

from app.core.security import UserContext
from app.db.llm_call_records import record_llm_call, record_missing_llm_call_context
from app.db.router import get_session_for_tenant
from app.db.session import SessionLocal
from app.models.email import EmailDeliveryModel
from app.models.jobs import JobRunModel
from app.models.model_calls import LLMAccountingRejectionModel, LLMCallRecordModel
from app.providers.llm_call_context import LLMCallContext
from app.repositories.runtime import scoring_repository
from app.repositories.store import store
from app.schemas.contracts import ReviewQueueItem, SubmissionReviewCreateRequest
from app.services.assessment_runs import assessment_run_export_csv, get_assessment_dashboard
from app.services.cohort_exports import assessment_run_event_export_csv
from app.services.email_deliveries import apply_delivery_status
from app.services.email_staging import stage_email_delivery
from app.services.submission_reviews import submit_review
from scripts.seed_internal_testing_participants import participant_specs


SEED_VERSION = "2026-08-13.r1"
TENANT_ID = "it_alpha"
EMPTY_TENANT_ID = "it_beta"
DIMENSION_KEYS = (
    "delegation",
    "description",
    "discernment",
    "diligence",
    "deliver",
)
PRICED_REQUEST_FINGERPRINT = hashlib.sha256(
    b"internal-testing-fixture-priced"
).hexdigest()
UNPRICED_REQUEST_FINGERPRINT = hashlib.sha256(
    b"internal-testing-fixture-unpriced"
).hexdigest()
MISSING_CONTEXT_MODEL_ID = "internal-fixture/missing-context-v1"
EMAIL_DISPLAY_STATUSES = (
    "queued",
    "sent",
    "delivered",
    "opened",
    "delayed",
    "bounced",
    "suppressed",
    "complained",
    "failed",
)


def _reviewer_user(user_id: str) -> UserContext:
    return UserContext(
        role="hiring_specialist",
        user_id=user_id,
        organization_id=TENANT_ID,
        org_slug="it-alpha",
    )


def seed_human_reviews(session_id: UUID) -> dict:
    reviewer_ids = ("it_alpha_reviewer_a", "it_alpha_reviewer_b")
    existing = {
        str(payload["reviewer_id"])
        for payload in store.submission_reviews.values()
        if payload.get("tenant_id") == TENANT_ID
        and payload.get("session_id") == str(session_id)
    }
    if not existing:
        scoring_repository.save_review_item(
            ReviewQueueItem(
                session_id=session_id,
                tenant_id=TENANT_ID,
                reason="Synthetic paired-review calibration fixture.",
                created_by="internal-testing-fixture",
            )
        )
    review_scores = (
        (1, 2, 3, 4, 5),
        (2, 3, 4, 5, 4),
    )
    for reviewer_id, scores in zip(
        reviewer_ids,
        review_scores,
        strict=True,
    ):
        if reviewer_id in existing:
            continue
        submit_review(
            session_id,
            SubmissionReviewCreateRequest.model_validate(
                {
                    "dimension_scores": [
                        {
                            "name": name,
                            "weight": 2 if name == "discernment" else 1,
                            "score": score,
                        }
                        for name, score in zip(
                            DIMENSION_KEYS,
                            scores,
                            strict=True,
                        )
                    ],
                    "decision": "approved",
                    "reviewer_note": (
                        "Distinct synthetic internal-testing review."
                    ),
                }
            ),
            _reviewer_user(reviewer_id),
        )
    persisted = sorted(
        str(payload["reviewer_id"])
        for payload in store.submission_reviews.values()
        if payload.get("tenant_id") == TENANT_ID
        and payload.get("session_id") == str(session_id)
    )
    if persisted != list(reviewer_ids):
        raise RuntimeError("paired human-review fixture is inconsistent")
    return {
        "session_id": str(session_id),
        "review_count": len(persisted),
        "reviewer_ids": persisted,
    }


def _record_fixture_llm_call(*, priced: bool) -> None:
    request_fingerprint = (
        PRICED_REQUEST_FINGERPRINT if priced else UNPRICED_REQUEST_FINGERPRINT
    )
    with get_session_for_tenant(TENANT_ID) as db:
        exists = db.scalar(
            select(LLMCallRecordModel.id).where(
                LLMCallRecordModel.tenant_id == TENANT_ID,
                LLMCallRecordModel.request_fingerprint == request_fingerprint,
            )
        )
    if exists is not None:
        return
    model_id = (
        "internal-fixture/priced-v1"
        if priced
        else "internal-fixture/unpriced-v1"
    )
    record_llm_call(
        agent_type="scorer",
        provider="fixture",
        model_id_called=model_id,
        model_id_served=model_id,
        context=LLMCallContext(
            tenant_id=TENANT_ID,
            purpose=f"internal-testing/{SEED_VERSION}",
        ),
        request_fingerprint=request_fingerprint,
        request_params={"fixture": True},
        raw_response_body="{}",
        latency_ms=1,
        prompt_tokens=10,
        completion_tokens=5,
        total_tokens=15,
        cost_usd=Decimal("1.2500000000") if priced else None,
        cost_source="provider_reported" if priced else "unpriced",
        priced_model_id=model_id,
        pricing_catalog_version=(
            f"internal-fixture/{SEED_VERSION}" if priced else None
        ),
    )


def seed_operator_spend() -> tuple[dict, dict]:
    _record_fixture_llm_call(priced=True)
    _record_fixture_llm_call(priced=False)
    with SessionLocal() as db:
        missing_exists = db.scalar(
            select(LLMAccountingRejectionModel.id).where(
                LLMAccountingRejectionModel.model_id_called == MISSING_CONTEXT_MODEL_ID
            )
        )
    if missing_exists is None:
        record_missing_llm_call_context(
            agent_type="scorer",
            provider="fixture",
            model_id_called=MISSING_CONTEXT_MODEL_ID,
            model_id_served=MISSING_CONTEXT_MODEL_ID,
        )

    with get_session_for_tenant(TENANT_ID) as db:
        rows = list(
            db.scalars(
                select(LLMCallRecordModel).where(
                    LLMCallRecordModel.tenant_id == TENANT_ID,
                    LLMCallRecordModel.request_fingerprint.in_(
                        (PRICED_REQUEST_FINGERPRINT, UNPRICED_REQUEST_FINGERPRINT)
                    ),
                )
            )
        )
    with SessionLocal() as db:
        rejection_count = len(
            list(
                db.scalars(
                    select(LLMAccountingRejectionModel).where(
                        LLMAccountingRejectionModel.model_id_called
                        == MISSING_CONTEXT_MODEL_ID
                    )
                )
            )
        )
    priced_rows = [row for row in rows if row.cost_usd is not None]
    unpriced_rows = [row for row in rows if row.cost_source == "unpriced"]
    if len(priced_rows) != 1 or len(unpriced_rows) != 1 or rejection_count != 1:
        raise RuntimeError("operator-spend fixture is inconsistent")
    priced = priced_rows[0]
    expected = {
        "priced_records": 1,
        "spend_usd": f"{Decimal(priced.cost_usd):.10f}",
        "unpriced_records": 1,
        "missing_attribution_rejections": 1,
    }
    detail = {
        "by_model_day_org": [
            {
                "organization_id": TENANT_ID,
                "date": priced.created_at.date().isoformat(),
                "model_id": priced.priced_model_id,
                "spend_usd": f"{Decimal(priced.cost_usd):.10f}",
            }
        ]
    }
    return expected, detail


def _storage_email_status(display_status: str) -> str:
    return "delivery_delayed" if display_status == "delayed" else display_status


def seed_email_display_states() -> dict[str, int]:
    participants = sorted(
        (
            payload
            for payload in store.assessment_participants.values()
            if payload.get("organization_id") == TENANT_ID
            and str(payload.get("participant_email", "")).startswith(
                "it-scored-"
            )
        ),
        key=lambda payload: str(payload["participant_email"]),
    )
    user = _reviewer_user("internal-testing-fixture")
    for display_status, participant in zip(
        EMAIL_DISPLAY_STATUSES,
        participants,
        strict=False,
    ):
        delivery_id = uuid5(
            NAMESPACE_URL,
            (
                f"aiw://{TENANT_ID}/internal-testing/{SEED_VERSION}/"
                f"email/{display_status}"
            ),
        )
        with get_session_for_tenant(TENANT_ID) as db:
            existing = db.get(EmailDeliveryModel, str(delivery_id))
            if existing is not None:
                if existing.status != _storage_email_status(display_status):
                    raise RuntimeError(
                        f"email fixture {display_status!r} is inconsistent"
                    )
                continue
            delivery = stage_email_delivery(
                db=db,
                user=user,
                kind="assessment_invite",
                recipient_email=str(participant["participant_email"]),
                subject="Synthetic internal-testing email fixture",
                html_body="<p>Synthetic internal-testing fixture.</p>",
                text_body="Synthetic internal-testing fixture.",
                reserved_token_hash=str(participant["launch_token_hash"]),
                reserved_token_expires_at=(
                    datetime.fromisoformat(
                        str(participant["launch_expires_at"])
                    )
                    if isinstance(
                        participant.get("launch_expires_at"),
                        str,
                    )
                    else participant.get("launch_expires_at")
                ),
                assessment_participant_id=UUID(str(participant["id"])),
                delivery_id=delivery_id,
            )
            now = datetime.now(timezone.utc)
            storage_status = _storage_email_status(display_status)
            if storage_status != "queued":
                apply_delivery_status(
                    delivery,
                    storage_status,
                    occurred_at=now,
                )
            if storage_status == "failed":
                delivery.last_error_class = "synthetic_fixture_failure"
                delivery.last_error_detail = (
                    "Synthetic internal-testing failure; no provider request."
                )
            job = db.get(JobRunModel, delivery.job_id)
            if job is None:
                raise RuntimeError("staged email fixture job is unavailable")
            # Complete the staged job before commit so workers cannot lease it.
            # Assessment dashboards and operator metrics read the stored delivery rows.
            job.status = "completed"
            job.result_payload = {"fixture_status": display_status}
            job.completed_at = now
            job.updated_at = now
            db.commit()
    with get_session_for_tenant(TENANT_ID) as db:
        seeded = list(
            db.scalars(
                select(EmailDeliveryModel).where(
                    EmailDeliveryModel.tenant_id == TENANT_ID,
                    EmailDeliveryModel.id.in_(
                        [
                            str(
                                uuid5(
                                    NAMESPACE_URL,
                                    (
                                        f"aiw://{TENANT_ID}/internal-testing/"
                                        f"{SEED_VERSION}/email/{status}"
                                    ),
                                )
                            )
                            for status in EMAIL_DISPLAY_STATUSES
                        ]
                    ),
                )
            )
        )
    counts = {status: 0 for status in sorted(EMAIL_DISPLAY_STATUSES)}
    for row in seeded:
        display = "delayed" if row.status == "delivery_delayed" else row.status
        counts[display] += 1
    if any(count != 1 for count in counts.values()):
        raise RuntimeError("email display-state fixture is inconsistent")
    return counts


def export_row_counts(run_id: UUID) -> dict[str, int]:
    participant_csv = assessment_run_export_csv(
        run_id=run_id,
        tenant_id=TENANT_ID,
    )
    event_csv = assessment_run_event_export_csv(
        run_id=run_id,
        tenant_id=TENANT_ID,
    )
    return {
        "participant_rows": len(
            list(csv.DictReader(io.StringIO(participant_csv)))
        ),
        "event_rows": len(list(csv.DictReader(io.StringIO(event_csv)))),
    }


def manifest_participants(run_id: UUID) -> list[dict]:
    dashboard = get_assessment_dashboard(
        run_id=run_id,
        tenant_id=TENANT_ID,
    )
    specs = {spec.email: spec for spec in participant_specs()}
    participants = []
    for participant in dashboard.participants:
        spec = specs[participant.participant_email]
        participants.append(
            {
                "key": spec.key,
                "id": str(participant.id),
                "run_id": str(run_id),
                "session_id": (
                    str(participant.session_id)
                    if participant.session_id is not None
                    else None
                ),
                "status": participant.status,
                "fixture_state": spec.fixture_state,
                "unit": spec.unit,
                "role": spec.role,
            }
        )
    return sorted(participants, key=lambda item: item["key"])
