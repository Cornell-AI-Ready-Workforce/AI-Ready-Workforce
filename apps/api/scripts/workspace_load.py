"""Measure active candidate workspaces followed by synchronized scoring submissions."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import re
import sys
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import AsyncExitStack
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier, BrokenBarrierError
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import httpx
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.workspace_load_turn import pending_turn, settled_outcome
from scripts.scale_post_submit import DebriefReadFailure, post_submit
from scripts.scale_artifacts import UnsupportedArtifactFormat, revision_payload, save_artifact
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


def _settles_turn(item: dict, message_id: str) -> bool:
    """The reply, Change Set, failure, or stop that ends message_id's turn."""
    kind = item.get("kind")
    if kind == "message":
        message = item["message"]
        return message.get("role") == "assistant" and message.get("metadata", {}).get("request_message_id") == message_id
    stopped = kind == "assistant_turn" and item.get("outcome") == "stopped"
    return (stopped or kind in {"change_set", "assistant_failure"}) and item.get("request_message_id") == message_id


async def _gather_load_tasks(*coroutines):
    """Drain sibling tasks on failure before the batch closes their clients."""
    tasks = [asyncio.create_task(coroutine) for coroutine in coroutines]
    try:
        return await asyncio.gather(*tasks)
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


async def run_batch_load(
    base_url: str, participants: list[dict], *, active_seconds: float = 300, launch_seconds: float = 60,
    additional_base_urls: tuple[str, ...] = (),
    idle_poll_seconds: float = 4, active_poll_seconds: float = 2,
    turn_interval_seconds: float = 60, save_interval_seconds: float = 30,
    request_timeout: float = 300, max_p95_ms: float = 500,
    score_deadline_seconds: float = 900, post_poll_seconds: float = 3, chat_poll_seconds: float = 1,
    turn_overhead_ms: float = 5000,
    seed: int = 406,
) -> dict:
    """Launch a batch while polls continue independently of model latency."""
    from scripts.scale_workload import model_delay

    parsed = urlsplit(base_url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password
            or parsed.query or parsed.fragment or parsed.path not in {"", "/"}
            or (parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"})):
        raise ValueError("Use HTTPS, or HTTP on loopback, without credentials or a path")
    if (not participants or min(idle_poll_seconds, active_poll_seconds, turn_interval_seconds,
                                save_interval_seconds, request_timeout, max_p95_ms) <= 0
            or active_seconds < 0 or not 0 <= launch_seconds <= 60):
        raise ValueError("Positive intervals and budgets required; launch window must be within 0..60 seconds")
    for origin in additional_base_urls:
        parsed_origin = urlsplit(origin)
        if parsed_origin.scheme != "http" or parsed_origin.hostname not in {"localhost", "127.0.0.1", "::1"} or parsed_origin.path not in {"", "/"} or parsed_origin.username or parsed_origin.password or parsed_origin.query or parsed_origin.fragment:
            raise ValueError("Additional API replicas must use local loopback URLs")
    origins = (base_url.rstrip('/'), *(url.rstrip('/') for url in additional_base_urls))
    metrics, errors, route_errors = defaultdict(list), Counter(), defaultdict(Counter)
    error_details = defaultdict(Counter)
    transport_errors = Counter()
    started, launches = time.monotonic(), []
    completed, active_completed = 0, 0
    cache, poll_counts, not_modified = {}, Counter(), Counter()
    conflicts, pending = Counter(), Counter()
    model_delays, turn_overheads, model_calls = [], [], Counter()
    completed_turn_ms = []
    turn_records, expected_outcomes = [], Counter()
    lifecycle_failures = Counter()
    request_routes = {}
    # Client cadence: cowork-poll.ts:8-19; loadBackendState fetches all three routes.
    async with AsyncExitStack() as stack:
        clients: dict[str | None, httpx.AsyncClient] = {}

        def client_for(authorization: str | None) -> httpx.AsyncClient:
            if authorization not in clients:
                # HTTP Core scans the pool on each request. Bound that cost per participant.
                anonymous = authorization is None
                client = httpx.AsyncClient(
                    base_url=origins[0],
                    trust_env=False,
                    timeout=request_timeout,
                    limits=httpx.Limits(
                        max_connections=100 if anonymous else 20,
                        max_keepalive_connections=20 if anonymous else 5,
                        keepalive_expiry=300,
                    ),
                )
                stack.push_async_callback(client.aclose)
                clients[authorization] = client
            return clients[authorization]

        async def request(method, path, route, headers, *, expected=200, conditional=False, waiting=False, turn=None, **kwargs):
            began = time.monotonic()
            key = (headers.get("Authorization"), path)
            headers = dict(headers)
            request_id = str(uuid4())
            headers["X-Request-Id"] = request_id
            request_routes[request_id] = route
            if conditional:
                poll_counts[route] += 1
                if key in cache:
                    headers["If-None-Match"] = cache[key][0]
            try:
                response = await client_for(key[0]).request(method, path, headers=headers, **kwargs)
                if response.status_code == 304 and conditional and key in cache:
                    not_modified[route] += 1
                    return cache[key][1]
                if response.status_code == 409:
                    conflicts[route] += 1
                if turn is not None:
                    turn["status"] = response.status_code
                    if pending_turn(response, turn, (time.monotonic() - began) * 1000):
                        return None
                    try:
                        delay = float(response.headers["X-Scale-Model-Delay-Ms"])
                        calls = int(response.headers["X-Scale-Model-Calls"])
                        turn_deadline = float(response.headers["X-Scale-Turn-Deadline-Ms"])
                        if (not math.isfinite(delay) or delay < 0 or calls < 0
                                or not math.isfinite(turn_deadline) or turn_deadline <= 0):
                            raise ValueError("Invalid model measurement")
                    except (KeyError, ValueError):
                        lifecycle_failures["missing_model_delay_measurement"] += 1
                    else:
                        turn.update(synthetic_delay_ms=delay, model_calls=calls, turn_deadline_ms=turn_deadline,
                                    measurement_received=True)
                        model_calls[str(calls)] += 1
                        if response.status_code == expected:
                            model_delays.append(delay)
                            elapsed_ms = (time.monotonic() - began) * 1000
                            completed_turn_ms.append(elapsed_ms)
                            turn_overheads.append(max(0, elapsed_ms - delay))
                try:
                    body = response.json()
                except ValueError:
                    errors[f"{response.status_code}:invalid_json"] += 1
                    route_errors[route][f"{response.status_code}:invalid_json"] += 1
                    return DebriefReadFailure() if waiting and response.status_code < 500 else None
                if (waiting and response.status_code == 409 and isinstance(body, dict)
                        and body.get("detail") in {"Assessment feedback is not ready yet.", "self_assessment_required"}):
                    pending[route] += 1
                    return None
                if response.status_code != expected:
                    code = body.get("error_code", "unspecified") if isinstance(body, dict) else "unspecified"
                    # Only bounded machine codes belong in reports; never response text.
                    if not isinstance(code, str) or not code.replace('_', '').isalnum() or len(code) > 80:
                        code = "unspecified"
                    errors[f"{response.status_code}:{code}"] += 1
                    route_errors[route][f"{response.status_code}:{code}"] += 1
                    detail = body.get("detail") if isinstance(body, dict) else None
                    if isinstance(detail, str) and re.fullmatch(r"[a-z]+(?:_[a-z0-9]+)+", detail) and len(detail) <= 80:
                        error_details[route][detail] += 1
                    return DebriefReadFailure(body) if waiting and 400 <= response.status_code < 500 else None
                if turn is not None:
                    turn["outcome"] = "completed"
                    # The deadline stops retries, not the synthetic provider's sleeping calls.
                    # A provider failure has no deadline-specific code and must still fail.
                    if (response.status_code == 201 and isinstance(body, dict)
                            and body.get("kind") == "assistant_message" and "error_code" not in body
                            and turn["measurement_received"] and turn["model_calls"] == 2
                            and turn["synthetic_delay_ms"] > turn["turn_deadline_ms"]):
                        turn["outcome"] = "turn_deadline_synthetic_delay"
                        expected_outcomes[turn["outcome"]] += 1
                if conditional:
                    if tag := response.headers.get("ETag"):
                        cache[key] = (tag, body)
                    else:
                        cache.pop(key, None)
                return body
            except httpx.HTTPError as exc:
                if turn is not None and isinstance(exc, httpx.ReadTimeout):
                    turn.update(outcome="awaiting_transport_settlement", transport_error="ReadTimeout",
                                transport_elapsed_ms=(time.monotonic() - began) * 1000)
                    return None
                if turn is not None:
                    turn["outcome"] = f"transport:{type(exc).__name__}"
                transport_errors[type(exc).__name__] += 1
                errors[f"transport:{type(exc).__name__}"] += 1
                route_errors[route][f"transport:{type(exc).__name__}"] += 1
                return None
            finally:
                if turn is None or turn["outcome"] != "awaiting_transport_settlement":
                    metrics[route].append((time.monotonic() - began) * 1000)

        async def workspace(index, participant):
            nonlocal completed, active_completed
            await asyncio.sleep(max(0, started + launch_seconds * index / len(participants) - time.monotonic()))
            origin = origins[index % len(origins)]
            study = "study_entry" in participant
            if study:
                entered = await request("POST", origin + "/v1/assessment-study-entry", "study_entry", {},
                                        expected=201, json=participant["study_entry"])
                if entered is None:
                    return
                participant = {**participant, "launch_token": parse_qs(urlsplit(entered["start_url"]).query)["token"][0]}
            if "launch_token" in participant:
                launches.append(time.monotonic())
                launched = await request("POST", origin + "/v1/assessment-launch", "launch", {}, expected=201,
                                         json={"token": participant["launch_token"]})
                if launched is None:
                    return
                participant = {**participant, **launched, "token": launched["access_token"]}
            headers = {"Authorization": f"Bearer {participant['token']}"}
            root = origin + f"/v1/sessions/{participant['session_id']}"
            if "launch_token" in participant:
                if await request("POST", root + "/events", "preflight", headers, expected=202, json={"events": [
                    {"event_type": "candidate_preflight_acknowledged", "payload": {}},
                    {"event_type": "preflight_completed", "payload": {}},
                ]}) is None:
                    return
                progress = await request("GET", root + "/workspace/progress", "progress", headers, conditional=True)
                if progress is None:
                    return
                for slot in progress["deliverables"]:
                    artifact_id = slot["eligible_artifact_ids"][0]
                    if await request("PUT", root + f"/workspace/deliverables/{slot['key']}/selection",
                                     "selection", headers, json={"artifact_id": artifact_id}) is None:
                        return
                    participant["artifact_id"] = artifact_id
                    if not await save_artifact(request, root, headers, participant, 0):
                        return
            else:
                launches.append(time.monotonic())
            deadline = time.monotonic() + active_seconds
            turning = False
            conversation = None
            conversation_updated = asyncio.Event()

            async def polls():
                nonlocal conversation
                first = True
                while first or time.monotonic() < deadline or turning:
                    first = False
                    _, conversation, _ = await _gather_load_tasks(*(
                        request("GET", root + f"/workspace/{route}", route, headers, conditional=True)
                        for route in ("progress", "conversation", "artifacts")
                    ))
                    conversation_updated.set()
                    active = turning or bool(conversation and conversation.get("active_turn"))
                    remaining = deadline - time.monotonic()
                    if turning and remaining <= 0:
                        remaining = active_poll_seconds
                    await asyncio.sleep(max(0, min(active_poll_seconds if active else idle_poll_seconds, remaining)))

            async def turns():
                nonlocal turning
                next_turn = time.monotonic()
                turn_rng = random.Random(f"{seed}:{index}")
                origin_rng = random.Random(f"{seed}:{index}:origin")
                turn_index = 0
                while time.monotonic() < deadline:
                    turning = True
                    try:
                        message = await request("POST", root + "/workspace/messages", "message", headers, expected=201,
                                                json={"body": "Candidate-visible source evidence."})
                        if message:
                            turn = {"participant": index, "turn": turn_index, "seed": turn_rng.getrandbits(64),
                                    "outcome": "request_error", "measurement_received": False}
                            delay_rng = random.Random(turn["seed"])
                            turn["planned_call_delays_ms"] = [model_delay(delay_rng) * 1000 for _ in range(2)]
                            turn["synthetic_delay_ms"] = sum(turn["planned_call_delays_ms"])
                            turn_index += 1
                            turn_records.append(turn)
                            turn_started = time.monotonic()
                            turn_origin = origin_rng.choice(origins)
                            turn["api_origin"] = turn_origin
                            await request("POST", turn_origin + f"/v1/sessions/{participant['session_id']}/workspace/assistant/turn", "assistant_turn",
                                          {**headers, "X-Scale-Seed": str(turn["seed"])},
                                          expected=201, turn=turn,
                                          json={"request_message_id": message["message_id"]})
                            if turn["outcome"] == "awaiting_transport_settlement":
                                # A lost response does not cancel the server's turn; never re-POST it.
                                planned_ms = sum(turn["planned_call_delays_ms"])
                                settle_deadline = turn_started + planned_ms / 1000 + 275
                                outcome = "transport_timeout_unsettled"
                                while time.monotonic() < settle_deadline:
                                    conversation_updated.clear()
                                    item = next((i for i in (conversation or {}).get("items", []) if _settles_turn(i, message["message_id"])), None)
                                    if item is not None:
                                        turn["settled_kind"] = item["kind"]
                                        if item["kind"] == "assistant_failure":
                                            code = item.get("error_code")
                                            outcome = (code if isinstance(code, str) and len(code) <= 80
                                                       and code.replace('_', '').isalnum() else "unspecified")
                                        elif item["kind"] == "assistant_turn":
                                            outcome = "assistant_turn_stopped"
                                        else:
                                            expected_timeout = (
                                                planned_ms + turn_overhead_ms >= request_timeout * 1000
                                                and (turn["transport_error"] == "ReadTimeout"
                                                     or turn["transport_elapsed_ms"] >= request_timeout * 1000)
                                            )
                                            outcome = settled_outcome(turn, expected_timeout)
                                        break
                                    try:
                                        await asyncio.wait_for(conversation_updated.wait(),
                                                               timeout=max(0, settle_deadline - time.monotonic()))
                                    except TimeoutError:
                                        break
                                turn["outcome"] = outcome
                                turn["settled_elapsed_ms"] = (time.monotonic() - turn_started) * 1000
                                turn["settle_poll_late_ms"] = max(0, turn["settled_elapsed_ms"] - planned_ms - turn_overhead_ms)
                                if outcome in {"completed_after_transport_timeout", "completed_after_acceptance"}:
                                    expected_outcomes[outcome] += 1
                                else:
                                    lifecycle_failures[outcome] += 1
                    finally:
                        turning = False
                    next_turn += turn_interval_seconds
                    await asyncio.sleep(max(0, min(deadline, next_turn) - time.monotonic()))

            async def saves():
                cycle, next_save = 0, time.monotonic()
                while time.monotonic() < deadline:
                    await save_artifact(request, root, headers, participant, cycle)
                    cycle += 1
                    next_save += save_interval_seconds
                    await asyncio.sleep(max(0, min(deadline, next_save) - time.monotonic()))
            await _gather_load_tasks(polls(), turns(), saves())
            active_completed += 1
            if study and not await post_submit(origin, root, headers, participant, request=request,
                    lifecycle_failures=lifecycle_failures, score_deadline_seconds=score_deadline_seconds,
                    post_poll_seconds=post_poll_seconds, chat_poll_seconds=chat_poll_seconds):
                return
            completed += 1
        finished = asyncio.Event()

        async def readiness():
            while not finished.is_set():
                await _gather_load_tasks(*(request("GET", origin + "/v1/meta/ready", "ready", {}) for origin in origins))
                try:
                    await asyncio.wait_for(finished.wait(), timeout=3)
                except TimeoutError:
                    pass

        async def run_workspaces():
            await _gather_load_tasks(*(workspace(index, participant) for index, participant in enumerate(participants)))
            finished.set()

        await _gather_load_tasks(readiness(), run_workspaces())
    elapsed = time.monotonic() - started
    routes = {name: {**latency_summary(values), "requests_per_second": len(values) / elapsed} for name, values in metrics.items()}
    spread = max(launches) - min(launches) if launches else None
    budgets = {route: max_p95_ms for route in ("progress", "conversation", "artifacts", "artifact_save")}
    budgets.update({route: 5000 for route in ("ready", "launch", "preflight", "study_entry", "task_2_launch") if route in routes})
    budgets.update({route: max_p95_ms for route in ("debrief", "scoring_job", "self_assessment_get", "feedback_chat") if route in routes})
    if model_delays:
        budgets["assistant_turn"] = latency_summary(model_delays)["p95_ms"] + turn_overhead_ms
    budget_latencies = {route: values["p95_ms"] for route, values in routes.items()}
    if completed_turn_ms:
        budget_latencies["assistant_turn"] = latency_summary(completed_turn_ms)["p95_ms"]
    failures = [f"{route}: p95 exceeds {budget} ms" for route, budget in budgets.items()
                if route == "assistant_turn" and budget_latencies.get(route, math.inf) > budget]
    if turn_overheads and latency_summary(turn_overheads)["p95_ms"] > turn_overhead_ms:
        failures.append(f"assistant_turn: p95 overhead exceeds {turn_overhead_ms} ms")
    if any(int(calls) != 2 for calls in model_calls):
        failures.append("assistant_turn: expected one tool call and one answer")
    if errors:
        failures.append("request_errors")
    if lifecycle_failures:
        failures.append("lifecycle_errors")
    if completed != len(participants):
        failures.append("incomplete_workspaces")
    if spread is None or spread > 60:
        failures.append("launch_spread")
    return {"participants": len(participants), "completed": completed, "active_completed": active_completed,
            "seed": seed, "turns": turn_records, "expected_outcomes": dict(expected_outcomes),
            "passed": False if failures else None, "failures": failures, "p95_budgets_ms": budgets,
            "server_latency_checked": False,
            "request_routes": {key: route for key, route in request_routes.items()
                               if route in budgets and route != "assistant_turn"},
            "request_timeout_seconds": request_timeout,
            "model_delay_ms": latency_summary(model_delays) if model_delays else None,
            "assistant_overhead_ms": latency_summary(turn_overheads) if turn_overheads else None,
            "assistant_overhead_budget_ms": turn_overhead_ms, "model_calls_per_turn": dict(model_calls),
            "post_poll_seconds": post_poll_seconds, "chat_poll_seconds": chat_poll_seconds,
            "conditional_polls": {route: {"count": count, "not_modified": not_modified[route],
                                         "share_304": not_modified[route] / count} for route, count in poll_counts.items()},
            "conflicts_409_by_route": dict(conflicts), "expected_pending_by_route": dict(pending),
            "lifecycle_failures": dict(lifecycle_failures),
            "elapsed_seconds": elapsed, "launch_spread_seconds": spread,
            "idle_poll_seconds": idle_poll_seconds, "active_poll_seconds": active_poll_seconds,
            "turn_interval_seconds": turn_interval_seconds, "save_interval_seconds": save_interval_seconds,
            "requests_per_second": sum(len(v) for v in metrics.values()) / elapsed,
            "routes": routes, "errors_by_status_code": dict(errors),
            "errors_by_route": {route: dict(counts) for route, counts in route_errors.items()},
            "transport_errors_by_type": dict(transport_errors),
            "error_details_by_route": {route: dict(counts) for route, counts in error_details.items()}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--api-base-url", action="append", default=[])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--participants", type=int, default=200)
    parser.add_argument("--mode", choices=("batch", "score-burst"), default="batch")
    parser.add_argument("--allow-pending", action="store_true")
    parser.add_argument("--seed", type=int, default=406)
    parser.add_argument("--launch-seconds", type=float, default=60)
    parser.add_argument("--turn-interval-seconds", type=float, default=60)
    parser.add_argument("--save-interval-seconds", type=float, default=30)
    parser.add_argument("--active-seconds", type=float, default=300)
    parser.add_argument("--interval-seconds", type=float, default=5)
    parser.add_argument("--score-deadline-seconds", type=float, default=900)
    parser.add_argument("--max-p95-ms", type=float, default=500)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if min(args.participants, args.interval_seconds, args.score_deadline_seconds, args.max_p95_ms) <= 0 or args.active_seconds < 0:
        parser.error("Counts and budgets must be positive; active duration must be nonnegative")
    try:
        participants = (load_participants(args.manifest, expected_count=args.participants) if args.mode == "score-burst"
                        else json.loads(args.manifest.read_text()))
        if len(participants) != args.participants:
            raise ValueError("Participant count mismatch")
        if args.mode == "batch":
            identities = [p["study_entry"]["participant_id"] if "study_entry" in p else p["launch_token"] for p in participants]
            if len(set(identities)) != args.participants:
                raise ValueError("Participant identities must be independent")
            if len({p["tenant_id"] for p in participants}) != 1:
                raise ValueError("The burst must use one tenant")
    except (ValueError, KeyError, TypeError):
        parser.error("Invalid participant manifest; see the workspace load runbook")
    if args.mode == "batch":
        report = asyncio.run(run_batch_load(
            args.base_url, participants, active_seconds=args.active_seconds, launch_seconds=args.launch_seconds,
            additional_base_urls=tuple(args.api_base_url),
            turn_interval_seconds=args.turn_interval_seconds, save_interval_seconds=args.save_interval_seconds,
            max_p95_ms=args.max_p95_ms, score_deadline_seconds=args.score_deadline_seconds,
            seed=args.seed,
        ))
    else:
        report = run_load(
            args.base_url, participants, active_seconds=args.active_seconds, interval_seconds=args.interval_seconds,
            score_deadline_seconds=args.score_deadline_seconds, max_p95_ms=args.max_p95_ms,
        )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    if args.mode == "batch":
        counts = report["expected_outcomes"]
        args.output.with_suffix(".md").write_text(
            "| Outcome | Count |\n| --- | ---: |\n"
            f"| completed_after_transport_timeout | {counts.get('completed_after_transport_timeout', 0)} |\n"
            f"| turn_deadline_synthetic_delay | {counts.get('turn_deadline_synthetic_delay', 0)} |\n"
        )
    print(json.dumps(report, indent=2))
    # Batch latency remains pending until scale_gate joins the API log events.
    pending = args.mode == "batch" and args.allow_pending and report["passed"] is None and not report["failures"]
    return 0 if report["passed"] is True or pending else 1


if __name__ == "__main__":
    raise SystemExit(main())
