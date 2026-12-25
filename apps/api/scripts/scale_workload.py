"""Synthetic lifecycle shared by the scale seeder and query-plan gate (#406)."""
from __future__ import annotations

import json
import logging
import os
import math
import random
import time
from contextvars import ContextVar
from pathlib import Path
import sys
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from scripts.scale_artifacts import revision_payload

API_ROOT = Path(__file__).resolve().parents[1]
# This is a development gate. Reuse authored synthetic fixtures without copying prompts.
sys.path.insert(0, str(API_ROOT / "tests"))
MODEL_DELAYS = ContextVar("scale_model_delays", default=None)
MODEL_RNG = ContextVar("scale_model_rng", default=None)


def model_delay(rng, *, median: float = 26, p95: float = 109, cap: float = 175) -> float:
    if not 0 < median <= p95 or cap <= 0 or not all(math.isfinite(v) for v in (median, p95, cap)):
        raise ValueError("Require finite positive model delays and p95 >= median")
    return min(cap, rng.lognormvariate(math.log(median), math.log(p95 / median) / 1.644853626951))


def working_times(count, minimum_seconds, seed):
    """Shuffle evenly spaced work windows independently of model delay draws."""
    durations = [minimum_seconds + 1200 * i / max(count - 1, 1) for i in range(count)]
    random.Random(f"{seed}:work").shuffle(durations)
    return durations


def install_pool_timing(service):
    """Use the telemetry checkout timer with a local metric sink instead of OTLP."""
    from app.core import telemetry

    logger = logging.getLogger("aiw.scale")
    original = telemetry.database_operation

    class PoolTiming:
        def record(self, seconds, attributes):
            logger.info(json.dumps({"event": "scale_pool_acquire", "service": service,
                                    "timestamp": time.time(),
                                    "wait_ms": seconds * 1000, "outcome": attributes["outcome"]}))

    runtime = SimpleNamespace(duration=PoolTiming())

    def timed(name):
        if name == "db.pool.acquire":
            return telemetry._database_duration(runtime, name)
        return original(name)

    telemetry.database_operation = timed


def configure(database_url: str) -> None:
    os.environ.update({
        "AIW_DATABASE_URL": database_url, "LITELLM_MODE": "PRODUCTION",
        "AIW_MODEL_PROVIDER": "smoke",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"' + 'b' * 64 + '"}',
        "AIW_ASSESSMENT_TOKEN_SECRET": "a" * 64,
        "AIW_AUTH_BOOTSTRAP_TOKEN": "aiw-scale-local",
        "AIW_ASSESSMENT_PUBLIC_RATE_LIMIT": "600",
    })
    if service := os.environ.get("AIW_SCALE_SERVICE"):
        install_pool_timing(service)


def create_api():
    """Local API factory; seeded request state stays outside application code."""
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.responses import JSONResponse
    configure(os.environ["AIW_DATABASE_URL"])
    seed = int(os.environ.get("AIW_SCALE_SEED", "406"))
    install_provider(None, seed=seed)
    from app.main import app
    from app.services.candidate_workspace_turn.lifecycle import _assistant_turn_stale_after

    async def model_delay_header(request, call_next):
        delays = []
        delay_token = MODEL_DELAYS.set(delays)
        web_seed = request.query_params.get("scale_seed")
        draw = web_seed if web_seed is not None else request.headers.get("X-Scale-Seed", seed)
        rng_token = MODEL_RNG.set(random.Random(int(draw)))
        try:
            response = await call_next(request)
            timing = {
                "X-Scale-Model-Delay-Ms": str(sum(delays) * 1000),
                "X-Scale-Model-Calls": str(len(delays)),
                "X-Scale-Turn-Deadline-Ms": str(_assistant_turn_stale_after().total_seconds() * 1000),
            }
            # The candidate proxy forwards the query and success body, but strips custom headers.
            if web_seed is not None and response.status_code == 201:
                body = json.loads(b"".join([chunk async for chunk in response.body_iterator]))
                return JSONResponse({**body, "_scale": timing}, status_code=201)
            if request.url.path.endswith("/debrief") and response.status_code == 409:
                # The proxy sanitizes detail. Preserve only the known pending state as a code.
                body = json.loads(b"".join([chunk async for chunk in response.body_iterator]))
                if body.get("detail") == "Assessment feedback is not ready yet.":
                    body["error_code"] = "feedback_pending"
                return JSONResponse(body, status_code=409)
            response.headers.update(timing)
            return response
        finally:
            MODEL_DELAYS.reset(delay_token)
            MODEL_RNG.reset(rng_token)

    return BaseHTTPMiddleware(app, dispatch=model_delay_header)


def install_provider(latency_seconds: float | None = 0, *, seed: int = 406,
                     worker_delays: dict | None = None) -> None:
    """Fake only the model boundary; retain real context reads and persistence."""
    from functools import wraps
    import hashlib
    import json
    import time
    from app.providers import registry
    from app.providers.smoke_provider import SmokeProvider, _smoke_workspace_context
    from app.providers.contracts import AssistantTurnToolCallProviderOutput
    from app.db.llm_call_records import record_llm_call
    rng = random.Random(seed)

    class ScaleProvider(SmokeProvider):
        def workspace_turn(self, prompt, **kwargs):
            delay = model_delay(MODEL_RNG.get() or rng) if latency_seconds is None else latency_seconds
            if (delays := MODEL_DELAYS.get()) is not None:
                delays.append(delay)
            time.sleep(delay)
            if not kwargs.get("tool_history"):
                artifact = _smoke_workspace_context(prompt)["artifacts"][0]
                return AssistantTurnToolCallProviderOutput(
                    kind="tool_call", tool_name="read", arguments={"artifact_id": artifact["artifact_id"]},
                    tool_call_id="scale-read", model=self.model, provider="smoke", latency_ms=int(delay * 1000),
                )
            return super().workspace_turn(prompt, **kwargs)

    def accounted(method):
        @wraps(method)
        def call(self, *args, **kwargs):
            started = time.monotonic()
            context = kwargs.get("context")
            if context is not None and context.purpose.startswith("feedback_assistant_"):
                if worker_delays is not None:
                    call_seed = f"{seed}:{context.job_id}:{context.purpose}:{hashlib.sha256(repr(args).encode()).hexdigest()}"
                    delay = model_delay(random.Random(call_seed), **worker_delays)
                else:
                    delay = model_delay(rng) if latency_seconds is None else latency_seconds
                time.sleep(delay)
            result = method(self, *args, **kwargs)
            if context is not None:
                body = getattr(result, "content", None) or json.dumps(getattr(result, "arguments", {}))
                record_llm_call(
                    agent_type=self.agent_type, provider="smoke", model_id_called=self.model,
                    model_id_served=self.model, context=context,
                    request_fingerprint=hashlib.sha256(repr(args).encode()).hexdigest(),
                    request_params={}, raw_response_body=body,
                    latency_ms=int((time.monotonic() - started) * 1000),
                )
                from app.core.analytics_events import emit_ai_call_completed
                emit_ai_call_completed(tenant_id=context.tenant_id, person_id=context.session_id or context.case_id,
                                       agent_type=self.agent_type, resolved_model=self.model,
                                       latency_ms=int((time.monotonic() - started) * 1000))
            return result
        return call

    for name in dir(SmokeProvider):
        if not name.startswith("_") and callable(getattr(SmokeProvider, name)):
            setattr(ScaleProvider, name, accounted(getattr(ScaleProvider, name)))
    registry.SmokeProvider = ScaleProvider


class HTTPStatusMismatch(AssertionError):
    def __init__(self, method, status_code, expected_status):
        self.method = method
        self.status_code = status_code
        self.expected_status = expected_status
        super().__init__(f"{method}: status={status_code}, expected={expected_status}")


def request(client, method, path, *, expected=200, **kwargs):
    response = client.request(method, path, **kwargs)
    if response.status_code not in (expected if isinstance(expected, tuple) else (expected,)):
        # Response bodies and URLs can contain credentials or candidate content.
        raise HTTPStatusMismatch(method, response.status_code, expected)
    return response.json()


def candidate_headers(candidate_id: str, tenant_id: str) -> dict:
    from app.core.security import issue_access_token
    return {"Authorization": "Bearer " + issue_access_token(
        role="candidate", user_id=candidate_id, tenant_id=tenant_id, expires_in_seconds=86400,
    ).access_token}


def create_catalog(client, tenant_id: str, manifest: Path) -> dict:
    from app.core.principal_context import PrincipalContext, with_principal
    from app.core.security import issue_access_token
    from app.services.org_directory import ensure_organization, ensure_user, ensure_membership
    ensure_organization(tenant_id, slug=tenant_id, name=tenant_id)
    with with_principal(PrincipalContext(tenant_id, "scale-owner", "staff", ("admin",))):
        ensure_user("scale-owner", email="scale-owner@example.test")
        ensure_membership(organization_id=tenant_id, user_id="scale-owner", role="admin")
    headers = {"Authorization": "Bearer " + issue_access_token(
        role="admin", user_id="scale-owner", tenant_id=tenant_id, expires_in_seconds=86400,
    ).access_token}
    from scripts.generation_tooling import PipelineClient
    from scripts.seed_qa_session import ensure_document_family
    from scripts.sync_family import sync_family
    from app.services.jobs import process_jobs_until_empty
    from app.services.workers import touch_worker_heartbeat

    class LocalClient(PipelineClient):
        def request(self, method, path, *, expected_status, step, json_payload=None, headers=None):
            return request(client, method, path, expected=expected_status,
                           headers={**self.headers, **(headers or {})}, json=json_payload)

        def poll_job(self, job_id, **kwargs):
            process_jobs_until_empty(worker_id="scale-worker")
            return self.get(f"/v1/jobs/{job_id}/result", step="job")

    local = LocalClient(base_url="http://testserver", token=headers["Authorization"].removeprefix("Bearer "))
    touch_worker_heartbeat("scale-worker")
    family = ensure_document_family(local, progress=lambda _: None, poll_deadline_seconds=120,
                                    poll_interval=0, manifest_path=manifest, tenant_id=tenant_id)
    sync_family(family_id=family["id"], manifest_path=manifest, client=local)
    run = request(client, "POST", "/v1/assessment-runs", expected=201, headers=headers, json={
        "title": "scale", "task_family_id": family["id"], "status": "active",
        "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback_chat", "oral_defense_required": False},
    })
    from app.db.session import SessionLocal
    from app.models.organizations import OrganizationModel
    from app.models.assessments import ScenarioAssignmentModel
    with SessionLocal() as db:
        db.get(OrganizationModel, tenant_id).study_entry_run_id = run["id"]
        # One configured scenario per tenant, never amplified with sessions.
        db.add(ScenarioAssignmentModel(
            id=str(uuid4()), tenant_id=tenant_id, scenario_id=family["id"], scenario_slug="scale",
            scenario_name="scale", source_version=family["version"], task_family_id=family["id"],
            run_id=run["id"], task_count=2, assigned_by="scale-owner", idempotency_key="scale",
        ))
        db.commit()
    return {"tenant_id": tenant_id, "run_id": run["id"], "headers": headers}


def create_participant(client, catalog: dict) -> dict:
    return enter(client, catalog["tenant_id"])


def launch(client, participant: dict) -> dict:
    payload = request(client, "POST", "/v1/assessment-launch", expected=201,
                      json={"token": participant["launch_token"]})
    return {**participant, "session_id": payload["session_id"], "candidate_id": payload["candidate_id"]}


def enter(client, tenant_id: str) -> dict:
    entered = request(client, "POST", "/v1/assessment-study-entry", expected=201,
                      json=arrival(tenant_id)["study_entry"])
    return {"tenant_id": tenant_id, "launch_token": parse_qs(urlsplit(entered["start_url"]).query)["token"][0]}


def arrival(tenant_id: str) -> dict:
    return {"tenant_id": tenant_id, "study_entry": {
        "participant_id": str(uuid4()), "assignment_id": str(uuid4()),
        "project_id": "scale", "org_slug": tenant_id,
    }}


def prepare(client, row: dict) -> dict:
    headers = candidate_headers(row["candidate_id"], row["tenant_id"])
    root = f"/v1/sessions/{row['session_id']}"
    request(client, "POST", f"{root}/events", expected=202, headers=headers, json={"events": [
        {"event_type": "candidate_preflight_acknowledged", "payload": {}},
        {"event_type": "preflight_completed", "payload": {}},
    ]})
    progress = request(client, "GET", f"{root}/workspace/progress", headers=headers)
    for slot in progress["deliverables"]:
        artifact_id = slot["eligible_artifact_ids"][0]
        save(client, {**row, "artifact_id": artifact_id, "headers": headers})
        request(client, "PUT", f"{root}/workspace/deliverables/{slot['key']}/selection", headers=headers,
                json={"artifact_id": artifact_id})
    return {**row, "artifact_id": artifact_id, "headers": headers}


def save(client, row: dict, *, content: str | None = None):
    root = f"/v1/sessions/{row['session_id']}/workspace/artifacts/{row['artifact_id']}"
    artifact = request(client, "GET", root, headers=row["headers"])
    payload = revision_payload(artifact, content=content)
    return request(client, "POST", root + "/revisions", expected=201, headers=row["headers"], json=payload)


def turn(client, row: dict):
    from scripts.workspace_load import _settles_turn
    root = f"/v1/sessions/{row['session_id']}/workspace"
    # Reuse the fixture's existing source content as synthetic input.
    message = request(client, "POST", root + "/messages", expected=201, headers=row["headers"],
                      json={"body": "Candidate-visible source evidence."})
    result = request(client, "POST", root + "/assistant/turn", expected=(201, 202), headers=row["headers"],
                     json={"request_message_id": message["message_id"]})
    deadline = time.monotonic() + 900
    while result.get("kind") == "running":
        if time.monotonic() >= deadline:
            raise TimeoutError("assistant_turn_unsettled")
        items = request(client, "GET", root + "/conversation", headers=row["headers"])["items"]
        result = next((item for item in items if _settles_turn(item, message["message_id"])), result)
        if result.get("kind") not in {"running", "message", "change_set"}:
            raise AssertionError("assistant_turn_not_completed")
        if result.get("kind") == "running":
            time.sleep(1)
    return result


def submit(client, row: dict):
    from app.services.workers import touch_worker_heartbeat
    touch_worker_heartbeat("scale-worker")
    return request(client, "POST", f"/v1/sessions/{row['session_id']}/submit", headers=row["headers"], json={})


def score(row: dict):
    from app.services.jobs import process_jobs_until_empty
    from app.repositories.runtime import session_repository
    from app.core.principal_context import PrincipalContext, with_principal
    process_jobs_until_empty(worker_id="scale-worker")
    with with_principal(PrincipalContext(row["tenant_id"], "scale-worker", "worker", ("worker",))):
        session = session_repository.get_session(row["session_id"])
        assert session.status == "scored", session.status


def self_assessment(client, row: dict):
    request(client, "POST", f"/v1/assessment-sessions/{row['session_id']}/self-assessment", expected=201,
            headers=row["headers"], json={"rating": 3})


def debrief(client, row: dict):
    return request(client, "GET", f"/v1/assessment-sessions/{row['session_id']}/debrief", headers=row["headers"])


def feedback_chat(client, row: dict):
    root = f"/v1/sessions/{row['session_id']}/feedback-chat"
    chat = request(client, "GET", root, headers=row["headers"])
    return request(client, "POST", root + "/messages", expected=202, headers=row["headers"],
                   json={"text": chat["suggestion_chips"][0]})


def next_task(client, row: dict) -> dict:
    from scripts.seed_qa_session import SYNTHETIC_QA_BODY
    root = f"/v1/assessment-sessions/{row['session_id']}"
    request(client, "POST", root + "/self-reflection", expected=201, headers=row["headers"],
            json={"did_well": " ".join([SYNTHETIC_QA_BODY] * 2), "improve_next": " ".join([SYNTHETIC_QA_BODY] * 2)})
    request(client, "POST", root + "/feedback-reaction", expected=201, headers=row["headers"],
            json={"usefulness": "very"})
    feedback = debrief(client, row)
    token = parse_qs(urlsplit(feedback["next_attempt_start_url"]).query)["token"][0]
    return launch(client, {"tenant_id": row["tenant_id"], "launch_token": token})
