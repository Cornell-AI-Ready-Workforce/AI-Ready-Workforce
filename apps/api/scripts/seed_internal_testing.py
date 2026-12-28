from __future__ import annotations

import argparse
from collections.abc import Mapping
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import UUID

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
REPO_ROOT = SCRIPT_ROOT.parents[2]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from app.core.dev_cleanup_target import require_local_cleanup_target
from app.core.principal_context import PrincipalContext, with_principal
from app.core.runtime_mode import RuntimeMode, is_production, parse_runtime_env
from app.db.session import engine, settings
from app.schemas.contracts import AssessmentRunPolicy
from app.services.assessment_runs import (
    revoke_assessment_participant,
)
from app.services.assessment_runs_lifecycle import (
    create_assessment_participant,
    create_assessment_run,
    launch_assessment_session,
    list_assessment_runs,
    regenerate_assessment_link,
)
from app.services.org_directory import (
    ensure_membership,
    ensure_organization,
    ensure_user,
    get_organization,
)
from app.repositories.runtime import (
    case_repository,
    session_repository,
)
from app.repositories.session_writes import SESSION_STATUS_EDGES
from app.repositories.store import store
from scripts.generation_tooling import add_connection_arguments, client_from_args
from scripts.seed_bundles import SeedEnvironment, operator_client, seed_bundle
from scripts.seed_internal_testing_reports import (
    EMPTY_TENANT_ID,
    SEED_VERSION,
    TENANT_ID,
    export_row_counts,
    manifest_participants,
    seed_email_display_states,
    seed_human_reviews,
    seed_operator_spend,
)
from scripts.seed_demo import DEFAULT_MANIFEST
from scripts.seed_internal_testing_participants import (
    ParticipantSpec,
    participant_specs,
)


SCHEMA_VERSION = "1.0.0"
DEFAULT_OUTPUT = REPO_ROOT / "output" / "internal_testing" / "manifest.json"
STAFF_ROLE_MATRIX = (
    ("it_alpha_admin", TENANT_ID, "admin"),
    ("it_alpha_manager", TENANT_ID, "hiring_manager"),
    ("it_alpha_reviewer_a", TENANT_ID, "hiring_specialist"),
    ("it_alpha_reviewer_b", TENANT_ID, "hiring_specialist"),
    ("it_beta_admin", EMPTY_TENANT_ID, "admin"),
)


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
                f"internal-testing run {title!r} belongs to another family. "
                "For a disposable local stack, reset the local database before seeding again."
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
        human_reviews = seed_human_reviews(review_session_id)
        spend_expected, operator_spend = seed_operator_spend()
        email_states = seed_email_display_states()
        export_counts = export_row_counts(populated.id)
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
        participants = manifest_participants(populated.id)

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

    require_local_cleanup_target(engine.url, settings.database_owner_url)
    operator = operator_client(args.base_url)
    environment_check = SeedEnvironment()
    # Bootstrap can provision the admin's organization. Existing tokens need no provisioning.
    environment_check.verify(operator)
    admin = client_from_args(args)
    admin.get("/health", step="API health")
    assigned = seed_bundle(operator, args.manifest.resolve(), TENANT_ID, admin=admin, environment=environment_check)
    return seed_fixture_records(
        family_id=UUID(assigned["task_family_id"]),
        family_version=str(assigned["source_version"]),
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
