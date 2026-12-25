"""Synchronized scoring submissions for the separate score-burst workload."""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
from pathlib import Path
from threading import Barrier, BrokenBarrierError
import time
from urllib.parse import urlsplit
from uuid import UUID

import requests

from scripts.scale_artifacts import UnsupportedArtifactFormat, revision_payload
from scripts.scale_latency import latency_summary


class LoadFailure(Exception):
    """A bounded diagnostic safe for the aggregate report."""


def load_participants(path: Path, *, expected_count: int) -> list[dict]:
    participants = json.loads(path.read_text())
    if not isinstance(participants, list) or len(participants) != expected_count:
        raise ValueError(f"Manifest must contain exactly {expected_count} participants")
    for row in participants:
        UUID(row["session_id"])
        UUID(row["artifact_id"])
        if not isinstance(row.get("token"), str) or not row["token"].strip():
            raise ValueError("Every participant requires a candidate token")
        contents = row.get("save_contents")
        if (not isinstance(contents, list) or len(contents) != 2 or contents[0] == contents[1]
                or not all(isinstance(value, str) and 0 < len(value) <= 200_000 for value in contents)):
            raise ValueError("Each editable artifact requires two distinct synthetic text revisions")
    for field in ("session_id", "token", "artifact_id"):
        if len({row[field] for row in participants}) != expected_count:
            raise ValueError("Participants must have independent sessions, tokens, and artifacts")
    return participants


def run_load(
    base_url: str, participants: list[dict], *, active_seconds: float = 300,
    interval_seconds: float = 5, score_deadline_seconds: float = 900,
    request_timeout: float = 30, max_p95_ms: float = 500, max_submission_spread_ms: float = 1000,
) -> dict:
    if not participants:
        raise ValueError("At least one participant is required")
    parsed = urlsplit(base_url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in {"", "/"}
            or (parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"})):
        raise ValueError("Use an HTTPS API base URL, or HTTP on local loopback, without credentials or a path")
    start = Barrier(len(participants))
    submit = Barrier(len(participants))
    wall_started = time.monotonic()
    started_at = datetime.now(timezone.utc).isoformat()

    def participant_run(participant):
        metrics = defaultdict(list)
        result = {"metrics": metrics, "error": None, "submitted_at": None, "completion_ms": None}
        submission_released = False
        root = f"{base_url.rstrip('/')}/v1/sessions/{participant['session_id']}"
        artifact_url = f"{root}/workspace/artifacts/{participant['artifact_id']}"

        with requests.Session() as client:
            client.trust_env = False
            client.headers["Authorization"] = f"Bearer {participant['token']}"

            def request(method, url, operation, expected=200, **kwargs):
                began = time.monotonic()
                try:
                    response = client.request(method, url, timeout=request_timeout, **kwargs)
                except requests.RequestException:
                    raise LoadFailure(f"{operation}_transport_error") from None
                finally:
                    metrics[operation].append((time.monotonic() - began) * 1000)
                if response.status_code != expected:
                    raise LoadFailure(f"{operation}_http_{response.status_code}")
                try:
                    return response.json()
                except ValueError:
                    raise LoadFailure(f"{operation}_invalid_json") from None

            try:
                session = request("GET", root, "preflight")
                if session.get("id") != participant["session_id"] or session.get("status") != "active":
                    raise LoadFailure("preflight_session_not_active")
                start.wait(timeout=request_timeout * 5)
                deadline = time.monotonic() + active_seconds
                cycle = 0
                while cycle == 0 or time.monotonic() < deadline:
                    cycle_started = time.monotonic()
                    for endpoint in ("artifacts", "conversation", "progress"):
                        body = request("GET", f"{root}/workspace/{endpoint}", "workspace_read")
                        if endpoint == "progress" and (
                            not body.get("deliverables")
                            or any(not item.get("selected_artifact_id") for item in body["deliverables"])
                        ):
                            raise LoadFailure("workspace_unlinked_deliverable")
                    artifact = request("GET", artifact_url, "workspace_read")
                    payload = revision_payload(artifact, content=participant["save_contents"][cycle % 2])
                    request("POST", f"{artifact_url}/revisions", "workspace_save", expected=201, json=payload)
                    cycle += 1
                    time.sleep(max(0, min(deadline, cycle_started + interval_seconds) - time.monotonic()))
                preflight = request("GET", f"{root}/score-preflight", "score_preflight")
                if preflight.get("status") != "ready":
                    raise LoadFailure("score_preflight_not_ready")
                # No participant submits until every workspace has finished and passed preflight.
                submit.wait(timeout=active_seconds + request_timeout * 5)
                submission_released = True
                result["submitted_at"] = time.monotonic()
                submitted = request("POST", f"{root}/submit", "submit", json={})
                job_id = str(UUID(submitted["score_job_id"]))
                deadline = result["submitted_at"] + score_deadline_seconds
                while time.monotonic() < deadline:
                    job = request("GET", f"{base_url.rstrip('/')}/v1/jobs/{job_id}", "job_poll")
                    if time.monotonic() >= deadline:
                        raise LoadFailure("score_deadline_exceeded")
                    if job.get("status") == "completed":
                        result["completion_ms"] = (time.monotonic() - result["submitted_at"]) * 1000
                        break
                    if job.get("status") in {"failed_permanent", "cancelled"}:
                        raise LoadFailure(f"score_{job['status']}")
                    time.sleep(min(interval_seconds, max(0, deadline - time.monotonic())))
                else:
                    raise LoadFailure("score_deadline_exceeded")
            except (LoadFailure, BrokenBarrierError, KeyError, ValueError, TypeError) as exc:
                # Abort both barriers on preparation failure so peers cannot hang or partially submit.
                if not submission_released:
                    start.abort()
                    submit.abort()
                result["error"] = str(exc) if isinstance(exc, (LoadFailure, UnsupportedArtifactFormat)) else "workload_aborted"
        return result

    with ThreadPoolExecutor(max_workers=len(participants)) as pool:
        results = list(pool.map(participant_run, participants))
    metrics = defaultdict(list)
    for result in results:
        for operation, samples in result["metrics"].items():
            metrics[operation].extend(samples)
    operations = {name: latency_summary(samples) for name, samples in metrics.items()}
    completions = [row["completion_ms"] for row in results if row["completion_ms"] is not None]
    submissions = [row["submitted_at"] for row in results if row["submitted_at"] is not None]
    spread = (max(submissions) - min(submissions)) * 1000 if submissions else None
    errors = dict(Counter(row["error"] for row in results if row["error"]))
    passed = (
        len(completions) == len(participants) and not errors
        and spread is not None and spread <= max_submission_spread_ms
        and all(operations.get(name, {}).get("p95_ms", math.inf) < max_p95_ms
                for name in ("workspace_read", "workspace_save", "submit"))
    )
    return {
        "participants": len(participants), "completed": len(completions), "passed": passed,
        "started_at": started_at, "finished_at": datetime.now(timezone.utc).isoformat(),
        "active_seconds": active_seconds, "interval_seconds": interval_seconds,
        "score_deadline_seconds": score_deadline_seconds, "max_p95_ms": max_p95_ms,
        "max_submission_spread_ms": max_submission_spread_ms, "submission_spread_ms": spread,
        "elapsed_seconds": time.monotonic() - wall_started, "operations": operations,
        "submit_to_score": latency_summary(completions) if completions else None, "errors": errors,
    }
