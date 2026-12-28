from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
REPO_ROOT = SCRIPT_ROOT.parents[2]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from requests import RequestException

from app.sim.assessment_run import request_candidate_debrief
from scripts.generation_tooling import (
    DEFAULT_POLL_DEADLINE_SECONDS,
    PipelineClient,
    add_connection_arguments,
    client_from_args,
)
from scripts.remote_gate_auth import bootstrap_user_id
from scripts.scale_artifacts import TEXT_FORMATS, revision_payload
from scripts.seed_bundles import operator_client, seed_bundle


DEFAULT_MANIFEST = (
    REPO_ROOT
    / "examples"
    / "assessments"
    / "mint-manifests"
    / "generator-smoke"
    / "manifest.yaml"
)

CANDIDATE_FINAL_RESPONSE = (
    "CS-101 requires immediate manager review because it is urgent, "
    "older than 24 hours, and above the refund approval threshold. "
    "I checked the assistant claim against queue.csv and "
    "refund_policy.md. The manager owns approval; the support "
    "specialist can continue CS-102 and CS-103 under the standard path."
)


def extract_launch_token(start_url: str) -> str:
    values = parse_qs(urlparse(start_url).query).get("token")
    token = values[0].strip() if values else ""
    if not token:
        raise RuntimeError("participant start URL is missing token")
    return token


def candidate_events() -> list[dict[str, Any]]:
    return [
        {
            "event_type": "candidate_preflight_acknowledged",
            "payload": {
                "source": "generator_e2e_smoke",
                "raw_content_opt_in": True,
            },
        },
        {
            "event_type": "preflight_completed",
            "payload": {"source": "generator_e2e_smoke"},
        },
    ]


def _participant(
    dashboard: dict[str, Any],
    participant_id: str,
) -> dict[str, Any]:
    participants = dashboard.get("participants")
    if not isinstance(participants, list):
        raise RuntimeError("assessment dashboard is missing participants")
    for participant in participants:
        if (
            isinstance(participant, dict)
            and str(participant.get("id")) == participant_id
        ):
            return participant
    raise RuntimeError("assessment dashboard is missing the expected participant")


def complete_required_workspace_deliverables(
    client: PipelineClient,
    *,
    session_id: str,
) -> None:
    progress = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        step="read required workspace deliverables",
    )
    deliverables = progress.get("deliverables")
    if not isinstance(deliverables, list) or not deliverables:
        raise RuntimeError(
            "candidate workspace progress is missing required deliverables"
        )

    for deliverable in deliverables:
        try:
            deliverable_key = deliverable["key"]
            artifact_id = deliverable["eligible_artifact_ids"][0]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(
                "candidate workspace deliverable is missing a seeded draft"
            ) from exc
        artifact = client.get(
            f"/v1/sessions/{session_id}/workspace/artifacts/{artifact_id}",
            step=f"read seeded workspace deliverable {deliverable_key}",
        )
        try:
            latest_revision = artifact["latest_revision"]
            base_revision_id = latest_revision["revision_id"]
            base_content_hash = latest_revision["content_hash"]
            base_content = latest_revision["content"]
        except (KeyError, TypeError) as exc:
            raise RuntimeError("candidate workspace seeded draft is invalid") from exc
        if not all(
            isinstance(value, str) and value
            for value in (
                deliverable_key,
                artifact_id,
                base_revision_id,
                base_content_hash,
                base_content,
            )
        ):
            raise RuntimeError("candidate workspace seeded draft is invalid")

        content = CANDIDATE_FINAL_RESPONSE
        if artifact["format"] in TEXT_FORMATS:
            content = (
                f"{base_content.rstrip()}\n\nCandidate smoke revision:\n"
                f"{CANDIDATE_FINAL_RESPONSE}"
            )
        client.post(
            (
                f"/v1/sessions/{session_id}/workspace/artifacts/"
                f"{artifact_id}/revisions"
            ),
            expected_status=201,
            step=f"revise required workspace deliverable {deliverable_key}",
            json_payload=revision_payload(artifact, content=content),
        )
        selection = client.request(
            "PUT",
            (
                f"/v1/sessions/{session_id}/workspace/deliverables/"
                f"{deliverable_key}/selection"
            ),
            expected_status=200,
            step=f"select required workspace deliverable {deliverable_key}",
            json_payload={"artifact_id": artifact_id},
        )
        if selection.get("selected_artifact_id") != artifact_id:
            raise RuntimeError(
                "candidate workspace deliverable did not link: "
                f"{deliverable_key}"
            )


def run_smoke(args: argparse.Namespace) -> dict[str, Any]:
    started = time.monotonic()
    manifest_path = args.manifest.resolve()
    if args.user_id is None:
        args.user_id = bootstrap_user_id(args.tenant_id, "admin", default="generation-operator")
    admin_client = client_from_args(args)

    admin_client.get("/health", step="API health")
    wait_for_worker(admin_client)

    # The assignment creates the run; the seed gives it the old seed policy (seed_bundles.SEED_POLICY).
    assigned = seed_bundle(operator_client(args.base_url), manifest_path, str(args.tenant_id), admin=admin_client, smoke=True)
    result = score_assigned_run(
        admin_client, str(assigned["run_id"]), base_url=args.base_url,
        poll_deadline_seconds=args.poll_deadline_seconds, poll_interval=args.poll_interval,
    )
    return {
        "status": "passed",
        "wall_clock_seconds": round(time.monotonic() - started, 3),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "manifest": str(manifest_path),
        "scenario_id": assigned["scenario_id"],
        "task_family_id": str(assigned["task_family_id"]),
        "run_id": str(assigned["run_id"]),
        **result,
    }


def wait_for_worker(admin_client: PipelineClient, *, timeout_seconds: float = 30) -> None:
    deadline = time.monotonic() + timeout_seconds
    while True:
        health = admin_client.get("/v1/workers/health", step="worker health")
        status = health["overall_status"]
        if status == "ok":
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"worker health timed out after {timeout_seconds}s: overall_status={status}")
        time.sleep(min(1.0, remaining))


def score_assigned_run(
    admin_client: PipelineClient,
    run_id: str,
    *,
    base_url: str,
    poll_deadline_seconds: float = DEFAULT_POLL_DEADLINE_SECONDS,
    poll_interval: float = 1.0,
) -> dict[str, Any]:
    participant = admin_client.post(
        f"/v1/assessment-runs/{run_id}/participants",
        expected_status=201,
        step="create assessment participant",
        json_payload={
            "participant_label": "Generator smoke candidate",
            "participant_email": (
                f"generator-smoke-{run_id[:12]}@example.test"
            ),
        },
    )
    participant_id = str(participant["id"])
    launch_token = extract_launch_token(str(participant.get("start_url") or ""))
    launch = admin_client.post(
        "/v1/assessment-launch",
        expected_status=201,
        step="launch assessment session",
        json_payload={"token": launch_token},
    )
    session_id = str(launch["session_id"])
    candidate_token = str(launch.get("access_token") or "")
    if not candidate_token:
        raise RuntimeError("assessment launch response is missing candidate access token")
    candidate_client = PipelineClient(base_url=base_url, token=candidate_token)
    candidate_client.post(
        f"/v1/sessions/{session_id}/events",
        expected_status=202,
        step="ingest preflight acknowledgement",
        json_payload={"events": candidate_events()},
    )
    complete_required_workspace_deliverables(
        candidate_client,
        session_id=session_id,
    )
    preflight = candidate_client.get(
        f"/v1/sessions/{session_id}/score-preflight",
        step="candidate score preflight",
    )
    if preflight.get("status") != "ready":
        raise RuntimeError(
            f"candidate score preflight was not ready for session {session_id}"
        )
    submitted = candidate_client.post(
        f"/v1/sessions/{session_id}/submit",
        expected_status=200,
        step="submit candidate session",
        json_payload={"final_response": CANDIDATE_FINAL_RESPONSE},
    )
    score_job_id = str(submitted.get("score_job_id") or "")
    if not score_job_id:
        raise RuntimeError("submit response is missing the automatic scoring job id")
    score_result = admin_client.poll_job(
        score_job_id,
        deadline_seconds=poll_deadline_seconds,
        interval_seconds=poll_interval,
    )
    dashboard = admin_client.get(
        f"/v1/assessment-runs/{run_id}",
        step="read scored assessment dashboard",
    )
    dashboard_participant = _participant(dashboard, participant_id)
    if dashboard_participant.get("status") != "scored":
        raise RuntimeError(
            f"assessment participant did not reach scored status for session {session_id}"
        )
    response = request_candidate_debrief(base_url, candidate_token, session_id)
    if response.status_code != 200:
        raise RuntimeError(
            f"read candidate feedback failed: status={response.status_code}"
        )
    debrief = response.json()
    if not isinstance(debrief, dict):
        raise RuntimeError("read candidate feedback failed: expected JSON object")
    if str(debrief.get("session_id")) != session_id:
        raise RuntimeError(
            f"candidate feedback returned the wrong session, expected {session_id}"
        )

    return {
        "participant_id": participant_id,
        "session_id": session_id,
        "score_job_id": score_job_id,
        "participant_status": dashboard_participant.get("status"),
        "feedback_served": True,
        "score_status": score_result.get("status"),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run the full library-bundle-to-scored-assessment API smoke: import and "
            "assign the synthetic sample, then launch, submit and score one session."
        )
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="Synthetic smoke manifest; its folder is the library bundle",
    )
    parser.add_argument(
        "--poll-deadline-seconds",
        type=float,
        default=DEFAULT_POLL_DEADLINE_SECONDS,
        help="Operator deadline for the durable score job",
    )
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument(
        "--manifest-out",
        type=Path,
        help="Optional path for the redacted smoke result JSON",
    )
    add_connection_arguments(parser)
    parser.set_defaults(user_id=os.getenv("AIW_GENERATION_OPERATOR_USER_ID"))
    return parser


def main() -> int:
    args = _parser().parse_args()
    try:
        result = run_smoke(args)
    except RequestException as exc:
        print(f"generator-e2e-smoke failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    except (RuntimeError, ValueError) as exc:
        print(f"generator-e2e-smoke failed: {exc}", file=sys.stderr)
        return 1
    encoded = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.manifest_out is not None:
        output_path = args.manifest_out.resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(encoded, encoding="utf-8")
    print(encoded, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
