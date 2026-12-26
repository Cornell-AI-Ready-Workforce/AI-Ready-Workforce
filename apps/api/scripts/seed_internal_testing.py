from __future__ import annotations

import argparse
from collections.abc import Mapping
import csv
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import NAMESPACE_URL, UUID, uuid5

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
REPO_ROOT = SCRIPT_ROOT.parents[2]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from sqlalchemy import select

from app.core.principal_context import PrincipalContext, with_principal
from app.core.runtime_mode import RuntimeMode, is_production, parse_runtime_env
from app.core.security import UserContext
from app.db.router import get_session_for_tenant
from app.db.session import SessionLocal
from app.models.email import (
    EmailDeliveryModel,
)
from app.models.jobs import (
    JobRunModel,
)
from app.models.model_calls import (
    LLMAccountingRejectionModel,
    LLMCallRecordModel,
)
from app.providers.llm_call_context import LLMCallContext
from app.schemas.contracts import (
    AssessmentRunPolicy,
    ReviewQueueItem,
    SubmissionReviewCreateRequest,
)
from app.services.assessment_runs import (
    assessment_run_export_csv,
    get_assessment_dashboard,
    revoke_assessment_participant,
)
from app.services.assessment_runs_lifecycle import (
    create_assessment_participant,
    create_assessment_run,
    launch_assessment_session,
    list_assessment_runs,
    regenerate_assessment_link,
)
from app.services.cohort_exports import assessment_run_event_export_csv
from app.services.email_deliveries import (
    apply_delivery_status,
)
from app.services.email_staging import stage_email_delivery
from app.db.llm_call_records import (
    record_llm_call,
    record_missing_llm_call_context,
)
from app.services.org_directory import (
    ensure_membership,
    ensure_organization,
    ensure_user,
    get_organization,
)
from app.repositories.runtime import (
    case_repository,
    scoring_repository,
    session_repository,
)
from app.repositories.session_writes import SESSION_STATUS_EDGES
from app.repositories.store import store
from app.services.submission_reviews import submit_review
from scripts.curation_sync import curate_family
from scripts.generation_tooling import (
    DEFAULT_MINT_POLL_DEADLINE_SECONDS,
    add_connection_arguments,
    client_from_args,
)
from scripts.mint_variant import load_manifest
from scripts.publish_family import publish_family
from scripts.seed_units import mint_family
from scripts.seed_internal_testing_participants import (
    ParticipantSpec,
    participant_specs,
)
from scripts.seed_demo import (
    DEFAULT_MANIFEST,
    DEFAULT_PUBLISH_TEMPLATE,
    require_seed_provider,
)


SCHEMA_VERSION = "1.0.0"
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
DEFAULT_OUTPUT = REPO_ROOT / "output" / "internal_testing" / "manifest.json"
STAFF_ROLE_MATRIX = (
    ("it_alpha_admin", TENANT_ID, "admin"),
    ("it_alpha_manager", TENANT_ID, "hiring_manager"),
    ("it_alpha_reviewer_a", TENANT_ID, "hiring_specialist"),
    ("it_alpha_reviewer_b", TENANT_ID, "hiring_specialist"),
    ("it_beta_admin", EMPTY_TENANT_ID, "admin"),
)


def family_pipeline_required(family: Mapping[str, object]) -> bool:
    # A re-run finds the idempotently minted family already published;
    # published families reject re-review, so curation/publish must skip.
    return str(family.get("status") or "") != "published"


def provider_guard_required(source_manifest: Mapping[str, object]) -> bool:
    # Authored manifests mint deterministic codex-authored content with no
    # model generation, so generation_diagnostics carries no provider.
    return str(source_manifest.get("generation_mode") or "").strip() != "authored"


def require_non_production_environment(environ: Mapping[str, str]) -> RuntimeMode:
    raw_value = environ.get("AIW_RUNTIME_ENV")
    runtime_env = parse_runtime_env(raw_value)
    if not raw_value or is_production(runtime_env):
        raise RuntimeError(
            "internal-testing seed requires an explicit non-production "
            "AIW_RUNTIME_ENV"
        )
    return runtime_env


def _fixture_principal() -> PrincipalContext:
    return PrincipalContext(
        tenant_id=TENANT_ID,
        user_id="internal-testing-fixture",
        actor_type="staff",
        roles=("admin",),
    )


def _seed_staff_role_matrix() -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    for identity, organization_id, role in STAFF_ROLE_MATRIX:
        ensure_user(
            identity,
            email=f"{identity.replace('_', '-')}@example.test",
            display_name=f"Synthetic {identity}",
        )
        ensure_membership(
            organization_id=organization_id,
            user_id=identity,
            role=role,
        )
        records.append(
            {
                "identity": identity,
                "organization_id": organization_id,
                "role": role,
                "status": "seeded",
            }
        )
    return records


def _single_attempt_keys(family_id: UUID) -> list[str] | None:
    family = case_repository.get_task_family(family_id)
    if family is None:
        raise RuntimeError(f"published family {family_id} is unavailable")
    attempts = [attempt.key for attempt in family.flow_config.attempts]
    if len(attempts) > 1 and family.flow_config.allow_single_attempt:
        return attempts[:1]
    return None


def _run_policy(*, findings: bool) -> AssessmentRunPolicy:
    if not findings:
        return AssessmentRunPolicy(
            condition_assignment="fixed",
            feedback_condition="ai_feedback",
            oral_defense_required=False,
        )
    headings = (
        "Synthetic overview",
        "Synthetic evidence",
        "Synthetic group pattern",
        "Synthetic limitations",
        "Synthetic next check",
    )
    return AssessmentRunPolicy.model_validate(
        {
            "condition_assignment": "fixed",
            "feedback_condition": "ai_feedback",
            "oral_defense_required": False,
            "pilot_findings": {
                "sections": [
                    {
                        "heading": heading,
                        "body": (
                            "Internal-testing fixture content only; it is not "
                            "a finding about a real person or organization."
                        ),
                    }
                    for heading in headings
                ]
            },
        }
    )


def _get_or_create_run(
    *,
    title: str,
    family_id: UUID,
    findings: bool,
) -> object:
    matches = [run for run in list_assessment_runs(tenant_id=TENANT_ID) if run.title == title]
    if len(matches) > 1:
        raise RuntimeError(f"multiple internal-testing runs named {title!r}")
    if matches:
        run = matches[0]
        if run.task_family_id != family_id:
            raise RuntimeError(
                f"internal-testing run {title!r} belongs to another family"
            )
        return run
    return create_assessment_run(
        tenant_id=TENANT_ID,
        title=title,
        status_value="active",
        created_by="internal-testing-fixture",
        task_family_id=family_id,
        attempt_keys=_single_attempt_keys(family_id),
        policy=_run_policy(findings=findings),
    )


def _get_or_create_participant(*, run_id: UUID, spec: ParticipantSpec):
    matches = [
        payload
        for payload in store.assessment_participants.values()
        if payload.get("organization_id") == TENANT_ID
        and payload.get("run_id") == str(run_id)
        and payload.get("participant_email") == spec.email
    ]
    if len(matches) > 1:
        raise RuntimeError(f"duplicate fixture participant {spec.key!r}")
    if matches:
        payload = matches[0]
        expires_at = payload.get("launch_expires_at")
        if (
            spec.fixture_state == "unlaunched"
            and expires_at is not None
        ):
            parsed = (
                datetime.fromisoformat(expires_at)
                if isinstance(expires_at, str)
                else expires_at
            )
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            if parsed <= datetime.now(timezone.utc):
                # Preserve the same participant identity/count while restoring
                # the required unlaunched-ready state after the normal link TTL.
                # The rotated bearer value is deliberately discarded.
                regenerate_assessment_link(
                    participant_id=UUID(str(payload["id"])),
                    tenant_id=TENANT_ID,
                )
                payload = store.assessment_participants[
                    UUID(str(payload["id"]))
                ]
        return payload, None
    participant = create_assessment_participant(
        tenant_id=TENANT_ID,
        run_id=run_id,
        participant_label=spec.label,
        participant_email=spec.email,
    )
    start_url = participant.start_url or ""
    if "token=" not in start_url:
        raise RuntimeError(f"fixture participant {spec.key!r} has no launch token")
    return store.assessment_participants[participant.id], start_url.split(
        "token=", 1
    )[1]


def _configure_launched_session(
    *,
    participant_payload: dict,
    launch_token: str | None,
    spec: ParticipantSpec,
) -> UUID:
    if participant_payload.get("session_id"):
        session_id = UUID(str(participant_payload["session_id"]))
    else:
        if launch_token is None:
            raise RuntimeError(f"fixture participant {spec.key!r} cannot launch")
        launched, _created = launch_assessment_session(token=launch_token)
        session_id = launched.session_id
        participant_payload = store.assessment_participants[
            UUID(str(participant_payload["id"]))
        ]

    session = session_repository.get_session(session_id)
    if session is None:
        raise RuntimeError(f"fixture session {session_id} is unavailable")
    if spec.fixture_state == "preflight_pending":
        return session_id

    desired_status = "submitted"
    if (
        session.status != desired_status
        and (session.status, desired_status) not in SESSION_STATUS_EDGES
    ):
        # A developer moved this session past submitted by hand. No declared edge leads back, so the
        # seed keeps the session, its participant and its score rows as they are.
        print(
            f"seed-internal-testing: kept session {session_id} in status {session.status}",
            file=sys.stderr,
        )
        return session_id
    if session.status != desired_status:
        session_repository.save_session(
            session.model_copy(
                update={
                    "status": desired_status,
                    "final_response": (
                        "Synthetic internal-testing response."
                    ),
                    "updated_at": datetime.now(timezone.utc),
                }
            )
        )
    if not any(
        event["event_type"] == "session_submitted"
        for event in session_repository.list_events(session_id)
    ):
        session_repository.append_events(
            session_id,
            [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {
                        "fixture_state": spec.fixture_state,
                    },
                },
                {
                    "event_type": "session_started",
                    "payload": {"fixture_state": spec.fixture_state},
                },
                {
                    "event_type": "session_submitted",
                    "payload": {"fixture_state": spec.fixture_state},
                },
            ],
            producer="session_lifecycle",
        )
    now = datetime.now(timezone.utc)
    updated_participant = {
        **participant_payload,
        "submitted_at": participant_payload.get("submitted_at") or now,
        "scored_at": None,
        "updated_at": now,
    }
    store.assessment_participants[UUID(str(participant_payload["id"]))] = (
        updated_participant
    )
    return session_id


def _manifest_participants(run_id: UUID) -> list[dict]:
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


def _reviewer_user(user_id: str) -> UserContext:
    return UserContext(
        role="hiring_specialist",
        user_id=user_id,
        organization_id=TENANT_ID,
        org_slug="it-alpha",
    )


def _seed_human_reviews(session_id: UUID) -> dict:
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


def _seed_operator_spend() -> tuple[dict, dict]:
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


def _seed_email_display_states() -> dict[str, int]:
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


def _export_row_counts(run_id: UUID) -> dict[str, int]:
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


def seed_fixture_records(
    *,
    family_id: UUID,
    family_version: str,
    environment: str,
    git_sha: str,
) -> dict:
    ensure_organization(
        TENANT_ID,
        slug="it-alpha",
        name="IT Alpha Synthetic",
    )
    ensure_organization(
        EMPTY_TENANT_ID,
        slug="it-beta",
        name="IT Beta Synthetic Empty",
    )
    role_matrix = _seed_staff_role_matrix()
    with with_principal(_fixture_principal()):
        populated = _get_or_create_run(
            title="IT-Populated",
            family_id=family_id,
            findings=True,
        )
        empty = _get_or_create_run(
            title="IT-Empty",
            family_id=family_id,
            findings=False,
        )
        failure = _get_or_create_run(
            title="IT-Failure-Drill",
            family_id=family_id,
            findings=False,
        )
        for spec in participant_specs():
            payload, launch_token = _get_or_create_participant(
                run_id=populated.id,
                spec=spec,
            )
            if spec.fixture_state == "unlaunched":
                continue
            if spec.fixture_state == "revoked":
                revoke_assessment_participant(
                    tenant_id=TENANT_ID,
                    run_id=populated.id,
                    participant_id=UUID(str(payload["id"])),
                    revoked_by_user_id="internal-testing-fixture",
                    reason="Synthetic internal-testing revoked state.",
                )
                continue
            _configure_launched_session(
                participant_payload=payload,
                launch_token=launch_token,
                spec=spec,
            )

        scored_review_payload = next(
            payload
            for payload in store.assessment_participants.values()
            if payload.get("organization_id") == TENANT_ID
            and payload.get("run_id") == str(populated.id)
            and payload.get("participant_email")
            == "it-scored-01@example.test"
        )
        review_session_id = UUID(str(scored_review_payload["session_id"]))
        human_reviews = _seed_human_reviews(review_session_id)
        spend_expected, operator_spend = _seed_operator_spend()
        email_states = _seed_email_display_states()
        export_counts = _export_row_counts(populated.id)
        if export_counts != {
            "participant_rows": 15,
            "event_rows": 62,
        }:
            raise RuntimeError(
                f"internal-testing export counts are inconsistent: {export_counts}"
            )

        alpha_org = get_organization(TENANT_ID)
        beta_org = get_organization(EMPTY_TENANT_ID)
        organizations = [
            {
                "key": "it_alpha",
                "id": alpha_org.organization_id,
                "slug": alpha_org.slug,
                "fixture_state": "populated_shared",
            },
            {
                "key": "it_beta",
                "id": beta_org.organization_id,
                "slug": beta_org.slug,
                "fixture_state": "empty_shared",
            },
        ]
        runs = {
            run.title: {
                "id": str(run.id),
                "title": run.title,
                "status": run.status,
                "pilot_findings_section_count": (
                    len(run.policy.pilot_findings.sections)
                    if run.policy.pilot_findings is not None
                    else 0
                ),
            }
            for run in (populated, empty, failure)
        }
        participants = _manifest_participants(populated.id)

    return {
        "schema_version": SCHEMA_VERSION,
        "seed_version": SEED_VERSION,
        "git_sha": git_sha,
        "environment": environment,
        "organizations": organizations,
        "not_seeded": [
            {
                "key": "it_isolated",
                "reason": (
                    "requires a pre-provisioned isolated-data route; the seed "
                    "does not weaken tenant routing configuration"
                ),
            },
            {
                "key": "it_unavailable",
                "reason": (
                    "an honest unavailable route requires external failure "
                    "configuration; the seed does not fabricate it"
                ),
            },
        ],
        "task_family": {
            "id": str(family_id),
            "version": family_version,
            "status": "published",
        },
        "runs": runs,
        "participants": participants,
        "role_matrix": role_matrix,
        "human_reviews": human_reviews,
        "operator_spend": operator_spend,
        "fixture_notes": [
            (
                "The unspecified submitted row is a deliberate legacy missing-"
                "context fixture; current preflight rejects that input."
            ),
            (
                "Email rows use the real delivery store and are made "
                "non-runnable in the same transaction; no provider is called."
            ),
        ],
        "expected_aggregates": {
            "funnel": {
                "invited": 15,
                "started": 13,
                "submitted": 12,
                "scored": 0,
            },
            "group_sizes": {
                "by_unit": {"unspecified": 0},
                "by_role": {"unspecified": 0},
            },
            "exports": export_counts,
            "spend": spend_expected,
            "email_display_states": email_states,
        },
    }


def _git_sha() -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    sha = completed.stdout.strip()
    if not sha:
        raise RuntimeError("git SHA is unavailable")
    return sha


def seed_internal_testing(args: argparse.Namespace) -> dict:
    environment = require_non_production_environment(os.environ)
    if args.tenant_id != TENANT_ID:
        raise RuntimeError(
            f"internal-testing seed requires --tenant-id {TENANT_ID!r}"
        )

    ensure_organization(
        TENANT_ID,
        slug="it-alpha",
        name="IT Alpha Synthetic",
    )
    ensure_organization(
        EMPTY_TENANT_ID,
        slug="it-beta",
        name="IT Beta Synthetic Empty",
    )

    manifest_path = args.manifest.resolve()
    publish_template = args.publish_template.resolve()
    source_manifest = load_manifest(manifest_path)
    materials_dir = manifest_path.parent / str(
        source_manifest["materials_dir"]
    )
    client = client_from_args(args)

    client.get("/health", step="API health")
    worker_health = client.get("/v1/workers/health", step="worker health")
    if worker_health.get("overall_status") != "ok":
        raise RuntimeError(
            "worker health is not ready for deterministic internal-testing "
            f"seeding: {worker_health}"
        )

    minted_id, family = mint_family(
        manifest_path=manifest_path,
        client=client,
        tenant_id=TENANT_ID,
        poll_deadline_seconds=args.poll_deadline_seconds,
        poll_interval=args.poll_interval,
    )
    family_id = UUID(minted_id)
    if provider_guard_required(source_manifest):
        require_seed_provider(family, live_provider=args.live_provider)
    if family_pipeline_required(family):
        curate_family(
            family_id=str(family_id),
            materials_dir=materials_dir,
            client=client,
            review_note=(
                "Named internal-testing operator synchronized and reviewed "
                "both synthetic PRO Intake source packs."
            ),
        )
        published = publish_family(
            family_id=str(family_id),
            manifest_path=manifest_path,
            template_path=publish_template,
            client=client,
        )
        if published.get("publish_status") != "published":
            raise RuntimeError(
                "internal-testing family did not reach published status"
            )
    family_version = str(family.get("version") or "").strip()
    if not family_version:
        raise RuntimeError("internal-testing family version is unavailable")

    return seed_fixture_records(
        family_id=family_id,
        family_version=str(family_version),
        environment=environment,
        git_sha=_git_sha(),
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Seed deterministic, synthetic internal-testing organizations, "
            "runs, cohort states, reports, usage, and email display states."
        )
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="PRO Intake assessment manifest",
    )
    parser.add_argument(
        "--publish-template",
        type=Path,
        default=DEFAULT_PUBLISH_TEMPLATE,
        help="Named internal-testing validity/governance template",
    )
    parser.add_argument(
        "--live-provider",
        action="store_true",
        help="Explicitly allow the stack's configured live generation provider",
    )
    parser.add_argument(
        "--poll-deadline-seconds",
        type=float,
        default=DEFAULT_MINT_POLL_DEADLINE_SECONDS,
        help="Operator deadline for the durable generate job",
    )
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Manifest output path",
    )
    add_connection_arguments(parser)
    parser.set_defaults(
        tenant_id=TENANT_ID,
        user_id="internal-testing-fixture",
    )
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        result = seed_internal_testing(args)
    except (RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"seed-internal-testing failed: {exc}", file=sys.stderr)
        return 1
    encoded = json.dumps(result, indent=2, sort_keys=True) + "\n"
    output_path = args.output.resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(encoded, encoding="utf-8")
    print(encoded, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
