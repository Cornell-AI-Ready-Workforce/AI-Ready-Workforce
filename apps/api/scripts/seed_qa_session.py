#!/usr/bin/env python
"""Seed a ready-to-open local Candidate Workspace QA session.

Usage::

    uv run python apps/api/scripts/seed_qa_session.py
    uv run python apps/api/scripts/seed_qa_session.py --state post-tour
    uv run python apps/api/scripts/seed_qa_session.py --state submitted --json

The script reads ``apps/api/.env.local`` or ``apps/api/.env`` without printing
secret values. The API must already be running; the frontend is needed only
when opening the returned URL. The manifest's folder is imported and assigned
as a library bundle, which needs AIW_PLATFORM_OPERATOR_EMAILS and
AIW_PLATFORM_OPERATOR_PASSWORD, or an operator token in AIW_QA_OPERATOR_TOKEN. A family reused from before the
scoring unit rule needs a database reset.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
from typing import Any
from urllib.parse import parse_qs, urlparse

SCRIPT_ROOT = Path(__file__).resolve().parent
API_ROOT = SCRIPT_ROOT.parent
REPO_ROOT = SCRIPT_ROOT.parents[2]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from scripts.curation_sync import curate_family
from scripts.generation_tooling import (
    DEFAULT_MINT_POLL_DEADLINE_SECONDS,
    PipelineClient,
    add_connection_arguments,
    client_from_args,
)
from scripts.publish_family import publish_family
from scripts.scale_artifacts import revision_payload
from scripts.seed_bundles import operator_client, seed_bundle


SYNTHETIC_QA_BODY = "SYNTHETIC LOCAL QA MEMO. This draft exists only to verify submission."
DEFAULT_APP_BASE_URL = "http://127.0.0.1:3024"
DEFAULT_MANIFEST = (
    REPO_ROOT / "examples" / "assessments" / "mint-manifests" / "ai-fluency-recovery-day-v3" / "manifest.yaml"
)
PUBLIC_MANIFEST = "examples/assessments/mint-manifests/generator-smoke/manifest.yaml"


def _missing_manifest_message(path: Path) -> str:
    return (
        f"QA family manifest missing: {path}. Pass --manifest or set AIW_QA_FAMILY_MANIFEST "
        f"(default: {DEFAULT_MANIFEST.relative_to(REPO_ROOT)}). Other pilot packs are private. "
        f"Public example: {PUBLIC_MANIFEST}."
    )


def build_run_payload(
    family_id: str, participant_key: str, feedback_condition: str = "ai_feedback"
) -> dict[str, Any]:
    timestamp = participant_key.removeprefix("qa-local-")
    return {
        "title": f"Local QA {timestamp}",
        "task_family_id": family_id,
        "status": "active",
        "policy": {
            "condition_assignment": "fixed",
            "feedback_condition": feedback_condition,
            "oral_defense_required": False,
        },
    }


def build_participant_payload(participant_key: str) -> dict[str, str]:
    return {
        "participant_label": participant_key,
        "participant_email": f"{participant_key}@example.test",
    }


def build_launch_payload(token: str) -> dict[str, str]:
    return {"token": token}




def event_batches_for_state(state: str) -> list[dict[str, list[dict[str, Any]]]]:
    events = events_for_state(state)
    batches = [{"events": events[:2]}]
    if len(events) > 2:
        batches.append({"events": events[2:]})
    return batches




def build_selection_payload(artifact_id: str) -> dict[str, str]:
    return {"artifact_id": artifact_id}


def build_submit_payload() -> dict[str, str]:
    return {"final_response": SYNTHETIC_QA_BODY}


def events_for_state(state: str) -> list[dict[str, Any]]:
    """Build the public candidate events required to reach a QA state."""
    events: list[dict[str, Any]] = [
        {
            "event_type": "candidate_preflight_acknowledged",
            "payload": {
                "source": "seed_qa_session",
                "raw_content_opt_in": True,
            },
        },
        {
            "event_type": "preflight_completed",
            "payload": {"source": "seed_qa_session"},
        },
    ]
    if state in {"post-tour", "submitted"}:
        events.append(
            {
                "event_type": "cowork_tour_terminated",
                "payload": {"reason": "skipped"},
            }
        )
    return events


def select_published_document_family(
    families: list[dict[str, Any]],
    source_packs_by_id: dict[str, dict[str, Any]],
    *,
    preferred_title: str | None = None,
    case_titles_by_id: dict[str, str] | None = None,
    preferred_only: bool = False,
) -> dict[str, Any] | None:
    """Prefer the named case, then the first published Attempt 1 seed with a draft deliverable."""
    fallback = None
    for family in families:
        if family.get("status") != "published":
            continue
        attempts = (family.get("flow_config") or {}).get("attempts") or []
        attempt = next(
            (item for item in attempts if isinstance(item, dict) and item.get("key") == "attempt_1"),
            None,
        )
        pack = source_packs_by_id.get(str((attempt or {}).get("source_pack_id")))
        materials = pack.get("materials") if isinstance(pack, dict) else None
        if not isinstance(materials, list):
            continue
        deliverables = [material["metadata"] for material in materials
                        if isinstance(material, dict) and isinstance(material.get("metadata"), dict)
                        and material["metadata"].get("deliverable")]
        if any(metadata.get("content_mode") == "document_v1" or (
            metadata.get("presentation_type")
            and metadata.get("content_mode") not in {"deck_html_v1", "output_html_v1", "source_html_v1"}
        ) for metadata in deliverables):
            continue
        if any(
            isinstance(material, dict)
            and isinstance(material.get("metadata"), dict)
            and material["metadata"].get("candidate_visible") is True
            and bool(material["metadata"].get("deliverable"))
            and material["metadata"].get("ai_draft") is True
            for material in materials
        ):
            if preferred_title is not None and (case_titles_by_id or {}).get(str(family.get("case_id"))) == preferred_title:
                return family
            if fallback is None:
                fallback = family
    return None if preferred_only else fallback


def load_local_runtime_env(api_root: Path = API_ROOT) -> Path | None:
    """Load the local API env without replacing explicit caller overrides."""
    for name in (".env.local", ".env"):
        path = api_root / name
        if not path.is_file():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            if key:
                os.environ.setdefault(key, value)
        return path
    return None


def extract_launch_token(start_url: str) -> str:
    values = parse_qs(urlparse(start_url).query).get("token")
    token = values[0].strip() if values else ""
    if not token:
        raise RuntimeError("assessment participant start URL is missing token")
    return token


def _items(payload: dict[str, Any], *, resource: str) -> list[dict[str, Any]]:
    items = payload.get("items")
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        raise RuntimeError(f"{resource} response is missing items")
    return items


def _document_family_catalog(client: PipelineClient):
    families = _items(
        client.get(
            "/v1/task-families?limit=500",
            step="list local task families",
        ),
        resource="task-family list",
    )
    packs = _items(
        client.get("/v1/source-packs", step="list local source packs"),
        resource="source-pack list",
    )
    cases = _items(client.get("/v1/cases", step="list local cases"), resource="case list")
    return (
        families,
        {str(pack.get("id")): pack for pack in packs},
        {str(case["id"]): str(case["title"]) for case in cases},
    )


def ensure_document_family(
    client: PipelineClient,
    *,
    progress,
    poll_deadline_seconds: float = DEFAULT_MINT_POLL_DEADLINE_SECONDS,
    poll_interval: float = 1.0,
    manifest_path: Path,
    tenant_id: str,
) -> dict[str, Any]:
    from scripts.mint_variant import load_manifest
    from scripts.seed_units import mint_family

    families, packs, case_titles = _document_family_catalog(client)
    existing = select_published_document_family(
        families, packs, preferred_only=True)
    manifest = None
    if manifest_path.is_file():
        manifest = load_manifest(manifest_path)
        existing = select_published_document_family(
            families, packs, preferred_title=str(manifest["name"]),
            case_titles_by_id=case_titles, preferred_only=True,
        )
    if existing is not None:
        progress(f"Published family exists: {existing['id']}")
        return existing

    if manifest is None:
        raise ValueError(_missing_manifest_message(manifest_path))

    worker_health = client.get(
        "/v1/workers/health",
        step="check worker health before family mint",
    )
    if worker_health.get("overall_status") != "ok":
        raise RuntimeError(
            "no reusable family exists and the local worker is not ready to process the authored mint job"
        )

    family_id, family = mint_family(
        manifest_path=manifest_path,
        client=client,
        tenant_id=tenant_id,
        poll_deadline_seconds=poll_deadline_seconds,
        poll_interval=poll_interval,
    )
    if family.get("status") != "published":
        curate_family(
            family_id=family_id,
            materials_dir=manifest_path.parent / str(manifest["materials_dir"]),
            client=client,
            review_note=(
                "Local QA operator synchronized the public support materials without content changes."
            ),
        )
        published = publish_family(
            family_id=family_id,
            manifest_path=manifest_path,
            template_path=None,
            client=client,
        )
        if published.get("publish_status") != "published":
            raise RuntimeError(f"task family did not publish: {published}")
        family = client.get(
            f"/v1/task-families/{family_id}",
            step="confirm published family",
        )
    progress(f"Created published family {family_id}: {manifest['name']}")
    return family


def _prepare_submitted_session(
    client: PipelineClient,
    *,
    session_id: str,
    progress,
) -> str:
    workspace = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        step="read candidate deliverables",
    )
    deliverables = workspace.get("deliverables")
    if not isinstance(deliverables, list) or not deliverables:
        raise RuntimeError("candidate workspace has no required deliverables")

    for deliverable in deliverables:
        if not isinstance(deliverable, dict):
            raise RuntimeError("candidate workspace returned an invalid deliverable")
        eligible = deliverable.get("eligible_artifact_ids")
        if not isinstance(eligible, list) or not eligible:
            raise RuntimeError(f"deliverable {deliverable.get('key')} has no seeded artifact")
        deliverable_key = str(deliverable["key"])
        artifact_id = str(eligible[0])
        artifact = client.get(
            f"/v1/sessions/{session_id}/workspace/artifacts/{artifact_id}",
            step=f"read seeded deliverable {deliverable_key}",
        )
        client.post(
            f"/v1/sessions/{session_id}/workspace/artifacts/{artifact_id}/revisions",
            expected_status=201,
            step=f"write synthetic QA revision for {deliverable_key}",
            json_payload=revision_payload(
                artifact,
                content=SYNTHETIC_QA_BODY,
            ),
        )
        selection = client.request(
            "PUT",
            (f"/v1/sessions/{session_id}/workspace/deliverables/{deliverable_key}/selection"),
            expected_status=200,
            step=f"select synthetic QA revision for {deliverable_key}",
            json_payload=build_selection_payload(artifact_id),
        )
        if selection.get("selected_artifact_id") != artifact_id:
            raise RuntimeError(f"deliverable {deliverable_key} did not link the synthetic QA revision")

    preflight = client.get(
        f"/v1/sessions/{session_id}/score-preflight",
        step="check candidate scoring readiness",
    )
    if preflight.get("status") != "ready":
        raise RuntimeError(f"candidate scoring preflight is not ready: {preflight}")
    progress("Submitting clearly synthetic QA deliverables")
    submitted = client.post(
        f"/v1/sessions/{session_id}/submit",
        expected_status=200,
        step="submit synthetic QA session",
        json_payload=build_submit_payload(),
    )
    score_job_id = str(submitted.get("score_job_id") or "")
    if not score_job_id:
        raise RuntimeError("submitted session response is missing score_job_id")
    return score_job_id


def seed_operator(base_url: str) -> PipelineClient:
    """The e2e runner passes its shared operator token in AIW_QA_OPERATOR_TOKEN, so a seed adds no request to
    the API's limit of 20 operator sign-ins per minute. Without it, the seed signs in as the operator."""
    token = os.getenv("AIW_QA_OPERATOR_TOKEN")
    return PipelineClient(base_url=base_url, token=token) if token else operator_client(base_url)


def seed_qa_session(args: argparse.Namespace, *, progress) -> dict[str, str]:
    manifest = qa_manifest(args).resolve()
    if not manifest.is_file():
        raise ValueError(_missing_manifest_message(manifest))
    client = client_from_args(args)
    client.get("/health", step="check local API health")
    assigned = seed_bundle(seed_operator(args.base_url), manifest, str(args.tenant_id), admin=client)
    family_id = str(assigned["task_family_id"])
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    participant_key = f"qa-local-{timestamp}"
    run = client.post(
        "/v1/assessment-runs",
        expected_status=201,
        step="create local QA assessment run",
        json_payload=build_run_payload(
            family_id, participant_key, args.feedback_condition
        ),
    )
    run_id = str(run["id"])
    participant = client.post(
        f"/v1/assessment-runs/{run_id}/participants",
        expected_status=201,
        step="create local QA participant",
        json_payload=build_participant_payload(participant_key),
    )
    participant_id = str(participant["id"])
    start_path = str(participant.get("start_url") or "")
    launch = client.post(
        "/v1/assessment-launch",
        expected_status=201,
        step="launch local QA candidate session",
        json_payload=build_launch_payload(extract_launch_token(start_path)),
    )
    session_id = str(launch["session_id"])
    candidate_token = str(launch.get("access_token") or "")
    if not candidate_token:
        raise RuntimeError("assessment launch response is missing candidate access token")
    candidate_client = PipelineClient(
        base_url=str(args.base_url),
        token=candidate_token,
    )
    for index, batch in enumerate(event_batches_for_state(args.state), start=1):
        candidate_client.post(
            f"/v1/sessions/{session_id}/events",
            expected_status=202,
            step=f"prepare {args.state} candidate state batch {index}",
            json_payload=batch,
        )
    if args.state == "submitted":
        _prepare_submitted_session(
            candidate_client,
            session_id=session_id,
            progress=progress,
        )

    progress(f"Prepared {args.state} session {session_id}")
    url = f"{str(args.app_base_url).rstrip('/')}/{start_path.lstrip('/')}"
    return {
        "session_id": session_id,
        "participant_id": participant_id,
        "family_id": family_id,
        "run_id": run_id,
        "url": url,
        "state": str(args.state),
    }


def qa_manifest(args: argparse.Namespace) -> Path:
    """Choose the explicit manifest, environment override, or Recovery Day default."""
    if args.manifest is not None:
        return args.manifest
    return Path(os.getenv("AIW_QA_FAMILY_MANIFEST", str(DEFAULT_MANIFEST)))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Seed a ready-to-open local candidate QA session.")
    parser.add_argument(
        "--state",
        choices=("fresh", "post-tour", "submitted"),
        default="fresh",
    )
    parser.add_argument(
        "--app-base-url",
        default=os.getenv("AIW_APP_BASE_URL", DEFAULT_APP_BASE_URL),
        help="Candidate app base URL (default: AIW_APP_BASE_URL or %(default)s)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit the result as one JSON object on stdout",
    )
    parser.add_argument("--manifest", type=Path, default=None)
    parser.add_argument(
        "--feedback-condition",
        choices=("ai_feedback", "self_reflection", "ai_feedback_chat"),
        default="ai_feedback",
        help="Feedback condition frozen on the seeded run",
    )
    add_connection_arguments(parser)
    return parser


def main() -> int:
    load_local_runtime_env()
    args = _parser().parse_args()
    progress_stream = sys.stderr if args.json else sys.stdout

    def progress(message: str) -> None:
        print(message, file=progress_stream, flush=True)

    try:
        result = seed_qa_session(args, progress=progress)
    except (KeyError, RuntimeError, ValueError) as exc:
        print(f"seed-qa-session failed: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        print(result["url"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
