import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import json
import logging
import re
from time import perf_counter
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.concurrency import run_in_threadpool

from app.api.v1.router import api_router
from app.api.workspace_assistant_turn import _BACKGROUND_TURNS
from app.content.formats import FormatError
from app.schemas.document_look import LookValidationError
from app.schemas.score_protocols import (SCORING_PROTOCOL_RETIRED, SCORING_UNIT_REQUIRED, ScoringProtocolRetiredError,
                                         is_retired_protocol)
from app.core.config import get_settings
from app.core.database_errors import database_failure
from app.core.exception_logging import install_exception_logging
from app.core.telemetry import TelemetryRuntime
from app.core.telemetry_request import DatabaseRequestMetricsMiddleware
from app.core.principal_context import (
    ActorType,
    PlatformOperatorContext,
    PrincipalContext,
    VerifiedPrincipal,
    reset_current_principal,
    set_current_principal,
)
from app.core.request_context import poll_database_work, reset_request_id, set_request_id
from app.core.secrets import load_managed_secrets
from app.core.security import (
    AuthenticationUnavailable,
    OperatorApiKeyUnavailable,
    UserContext,
    _parse_bearer_token,
)
from app.core.startup_probe import StartupProbeError, run_startup_probe
from app.core.runtime_guard import (
    RuntimeEnvError,
    enforce_production_runtime_env,
)
from app.services.job_errors import job_error_detail


class _RequestLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        if record.name == "aiw.request":
            # Keep the ECS event entirely JSON, including failed requests.
            return record.getMessage()
        return super().format(record)


install_exception_logging(job_error_detail)
load_managed_secrets()
settings = get_settings()
logger = logging.getLogger("aiw.request")
if not logging.getLogger().handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(_RequestLogFormatter(logging.BASIC_FORMAT))
    logging.basicConfig(level=logging.INFO, handlers=[handler])


def _refuse_unsafe_production_config() -> None:
    """Validate runtime mode settings at API startup in every mode.

    Apply production hardening checks only in production mode. The launch
    scripts, ECS task commands, and image ``CMD`` run
    ``validate_runtime_env.py`` before uvicorn. This guard also covers direct
    uvicorn invocations and alternate launchers.
    """
    try:
        enforce_production_runtime_env()
    except RuntimeEnvError as exc:
        logger.error(json.dumps({"event": "production_config_guard_failed", "error": str(exc)}))
        raise


_refuse_unsafe_production_config()


def _refuse_unsafe_runtime_role() -> None:
    """Phase 2A.4 lifespan startup hook.

    Refuses to start when ``AIW_DATABASE_URL`` points at a privileged
    role (superuser / BYPASSRLS / table owner of TENANT_OWNED tables) or
    when the GUC machinery isn't reachable. SQLite (dev/test) skips.

    Set ``AIW_SKIP_STARTUP_PROBE=true`` ONLY for migrations or
    one-off admin scripts that intentionally connect under the owner
    role.
    """
    import os

    if os.getenv("AIW_SKIP_STARTUP_PROBE", "").strip().lower() in {"1", "true", "yes"}:
        return
    from app.db.session import engine

    try:
        result = run_startup_probe(engine)
    except StartupProbeError as exc:
        logger.error(json.dumps({"event": "startup_probe_failed", "error": str(exc)}))
        raise
    if result.skipped:
        return
    logger.info(
        json.dumps(
            {
                "event": "startup_probe_ok",
                "role_name": result.role_name,
                "is_super": result.is_super,
                "bypass_rls": result.bypass_rls,
                "owned_tenant_tables": list(result.owned_tenant_tables),
                "guc_round_trip_ok": result.guc_round_trip_ok,
            }
        )
    )


_refuse_unsafe_runtime_role()

if settings.model_provider == "litellm":
    from app.providers.litellm_keepalive import install_litellm_keepalive

    install_litellm_keepalive()

telemetry = TelemetryRuntime(settings, service_name="aiw-api")


@asynccontextmanager
async def api_lifespan(app: FastAPI) -> AsyncIterator[None]:
    from app.services.assessment_runs_entry import verify_study_scoring_unit

    await run_in_threadpool(verify_study_scoring_unit)
    async with telemetry.lifespan(app):
        try:
            yield
        finally:
            await asyncio.gather(*_BACKGROUND_TURNS, return_exceptions=True)


app = FastAPI(
    title=settings.app_name, version=settings.api_version,
    telemetry=telemetry.fastapi_config, lifespan=api_lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


ERROR_CODE_BY_STATUS: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    422: "validation_error",
}
_DATABASE_POLL_PATH = re.compile(
    r"/v1/(?:sessions/[^/]+/(?:workspace/(?:progress|conversation|artifacts)|scoring-job)"
    r"|assessment-sessions/[^/]+/(?:debrief|self-assessment))/?"
)
ERROR_CODE_BY_DETAIL: dict[str, str] = {
    "Missing Idempotency-Key header": "missing_idempotency_key",
    "assistant is disabled in assessment_no_ai mode": "assistant_disabled_for_mode",
    "Case blueprint must be validated before generate": "case_blueprint_not_validated",
    "job_not_failed_permanent": "job_not_failed_permanent",
    "scoring_input_unavailable": "scoring_input_unavailable",
    "launch_family_changed": "launch_family_changed",
    "candidate_session_paused": "candidate_session_paused",
    "candidate_session_submit_paused": "candidate_session_submit_paused",
    "candidate_session_time_expired": "candidate_session_time_expired",
    "candidate_workspace_mutation_closed": "candidate_workspace_mutation_closed",
    "attempt_not_running": "attempt_not_running",
    "assistant_turn_in_progress": "assistant_turn_in_progress",
    SCORING_UNIT_REQUIRED: SCORING_UNIT_REQUIRED,
}

ERROR_CODE_BY_DETAIL_PREFIX: tuple[tuple[str, str], ...] = (
    ("deck_html_invalid:", "deck_html_invalid"),
    ("output_html_invalid:", "output_html_invalid"),
    (
        "A pending invite already exists for this email.",
        "pending_invite_exists",
    ),
    ("Case blueprint validation failed:", "blueprint_validation_failed"),
    ("unknown_template:", "blueprint_validation_failed"),
    ("unknown_block:", "blueprint_validation_failed"),
    ("unknown_tool:", "blueprint_validation_failed"),
    ("missing_primary_block", "blueprint_validation_failed"),
    ("missing_required_tool:", "blueprint_validation_failed"),
    ("incompatible_", "blueprint_validation_failed"),
    ("html_artifact_integrity_failed", "html_artifact_integrity_failed"),
)


def _request_id_for(request: Request) -> str:
    request_id = getattr(request.state, "request_id", None)
    if isinstance(request_id, str) and request_id:
        return request_id
    header_id = request.headers.get("x-request-id")
    if header_id and len(header_id) <= 255 and header_id.isascii() and header_id.isprintable():
        return header_id
    return str(uuid4())


def _error_payload(
    *,
    request: Request,
    status_code: int,
    detail: str,
    error_code: str | None = None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    resolved_error_code = error_code or ERROR_CODE_BY_DETAIL.get(detail)
    if resolved_error_code is None and detail.startswith("assistant_changeset_"):
        resolved_error_code = detail.split(":", 1)[0]
    if resolved_error_code is None:
        for prefix, prefix_error_code in ERROR_CODE_BY_DETAIL_PREFIX:
            if detail.startswith(prefix):
                resolved_error_code = prefix_error_code
                break
    if resolved_error_code is None:
        resolved_error_code = ERROR_CODE_BY_STATUS.get(status_code, "internal_error")
    return {
        "detail": detail,
        "error_code": resolved_error_code,
        "error_detail": detail,
        "request_id": _request_id_for(request),
        **(extra or {}),
    }


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    """Verifying authentication middleware (Phase 2A.1).

    Parses the Authorization header and runs full JWT crypto verification
    via ``_parse_bearer_token`` (signature, expiry, issuer, audience). On
    success:

    * Attaches a :class:`~app.core.security.UserContext` to ``request.state.user``.
    * Sets the verified principal in :data:`app.core.principal_context.current_principal`
      so the SQLAlchemy ``after_begin`` listener can issue
      ``set_config('app.current_tenant_id', ...)`` for RLS.

    Invalid / missing tokens leave both ``request.state.user`` and the
    principal contextvar empty. Auth rejection still happens at the route
    via ``Depends(require_roles(...))``; the contextvar's empty state
    just makes RLS fail closed for any code path that touches the DB
    without going through an authenticated route.

    Design rule: the principal is set ONLY from a fully verified token.
    Decoded-but-unverified inputs, hosts, slugs, and headers must never
    reach this codepath.
    """
    try:
        authorization = request.headers.get("authorization")
        user = await run_in_threadpool(_parse_bearer_token, authorization) if authorization else None
        request.state.authentication_unavailable = None
    except AuthenticationUnavailable as exc:
        # Identity lookups wrap database errors before a principal exists.
        cause = exc.__cause__ or exc.__context__
        if database_failure(cause) is not None:
            raise cause from None
        if isinstance(exc, OperatorApiKeyUnavailable):
            # An unrecorded key use reaches no route, public routes included.
            return JSONResponse(
                status_code=503,
                content=_error_payload(request=request, status_code=503, detail=str(exc)),
            )
        user = None
        request.state.authentication_unavailable = str(exc)
    request.state.user = user
    principal: VerifiedPrincipal | None = None
    if isinstance(user, UserContext):
        actor_type: ActorType = (
            "staff" if user.role != "candidate" else "candidate_session"
        )
        principal = PrincipalContext(
            tenant_id=user.tenant_id,
            user_id=user.user_id,
            actor_type=actor_type,
            roles=(user.role,),
        )
    elif isinstance(user, PlatformOperatorContext):
        principal = user
    token = set_current_principal(principal)
    try:
        return await call_next(request)
    finally:
        reset_current_principal(token)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = _request_id_for(request)
    request.state.request_id = request_id
    token = set_request_id(request_id)
    poll_token = poll_database_work.set(
        request.method == "GET" and _DATABASE_POLL_PATH.fullmatch(request.scope["path"]) is not None
    )
    started = perf_counter()
    try:
        response = await call_next(request)
    except Exception as exc:
        latency_ms = max(1, int((perf_counter() - started) * 1000))
        failure = database_failure(exc)
        if failure is None:
            logger.error(
                json.dumps(
                    {
                        "event": "request_failed",
                        "error_detail": job_error_detail(exc),
                        "request_id": request_id,
                        "method": request.method,
                        "path": request.scope["path"],
                        "latency_ms": latency_ms,
                        "status_code": 500,
                    }
                )
            )
            raise
        error_code, event, exception = failure
        # One countable event; never serialize SQL, parameters, or driver prose.
        logger.warning(json.dumps({
            "event": event, "exception": exception, "request_id": request_id,
            "method": request.method, "latency_ms": latency_ms, "status_code": 503,
        }))
        response = JSONResponse(
            status_code=503,
            headers={"Retry-After": "1"},
            content=_error_payload(
                request=request, status_code=503, detail=error_code,
                error_code=error_code,
                extra={"retryable": True} if request.method in {"GET", "HEAD"} else None,
            ),
        )
    finally:
        poll_database_work.reset(poll_token)
        reset_request_id(token)

    latency_ms = max(1, int((perf_counter() - started) * 1000))
    response.headers["X-Request-Id"] = request_id
    logger.info(
        json.dumps(
            {
                "event": "request_completed",
                "request_id": request_id,
                "method": request.method,
                "path": request.scope["path"],
                "latency_ms": latency_ms,
                "status_code": response.status_code,
            }
        )
    )
    return response


app.add_middleware(DatabaseRequestMetricsMiddleware, runtime=telemetry)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    error_code = None
    extra: dict[str, Any] = {}
    if isinstance(exc.detail, dict):
        detail_value = exc.detail.get("detail")
        detail = (
            detail_value
            if isinstance(detail_value, str) and detail_value
            else "Request failed"
        )
        code_value = exc.detail.get("error_code")
        error_code = code_value if isinstance(code_value, str) else None
        extra = {
            key: value
            for key, value in exc.detail.items()
            if key not in {"detail", "error_code", "request_id"}
        }
    else:
        detail = str(exc.detail) if exc.detail is not None else "Request failed"
    return JSONResponse(
        status_code=exc.status_code,
        content=_error_payload(
            request=request,
            status_code=exc.status_code,
            detail=detail,
            error_code=error_code,
            extra=extra,
        ),
        headers=exc.headers,
    )


@app.exception_handler(FormatError)
async def format_exception_handler(request: Request, exc: FormatError):
    # A body or content mode the format registry refuses is a conflict with a sanitized code, not a server error.
    code = str(exc)
    return JSONResponse(
        status_code=409,
        content=_error_payload(request=request, status_code=409, detail=code, error_code=code),
    )


@app.exception_handler(ScoringProtocolRetiredError)
async def retired_protocol_exception_handler(request: Request, exc: ScoringProtocolRetiredError):
    # L539: a stored row of a protocol other than steps_v1 stays in the database, and no surface serves it.
    return JSONResponse(
        status_code=409,
        content=_error_payload(
            request=request, status_code=409, detail=str(exc), error_code=SCORING_PROTOCOL_RETIRED,
        ),
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    # A new flow config accepts steps_v1 only (L541). Any other string answers the named code.
    retired = next((error["input"] for error in exc.errors() if tuple(error["loc"][-2:]) == ("flow_config", "scoring_protocol")
                    and isinstance(error.get("input"), str) and is_retired_protocol(error["input"])), None)
    if retired is not None:
        return JSONResponse(status_code=422, content=_error_payload(
            request=request, status_code=422, detail=f"{SCORING_PROTOCOL_RETIRED}:{retired}", error_code=SCORING_PROTOCOL_RETIRED))
    look_error = next((error.get("ctx", {}).get("error") for error in exc.errors()
                       if isinstance(error.get("ctx", {}).get("error"), LookValidationError)), None)
    if look_error is not None:
        detail = str(look_error)
        return JSONResponse(status_code=422, content=_error_payload(
            request=request, status_code=422, detail=detail, error_code=detail.partition(":")[0]))
    detail = "Request validation failed"
    return JSONResponse(
        status_code=422,
        content=_error_payload(request=request, status_code=422, detail=detail, error_code="validation_error"),
    )


app.include_router(api_router)
