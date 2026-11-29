"""Allowlisted diagnostics for durable jobs; exception messages are never retained."""

from functools import cache
import json
import re
import sys
from typing import get_args

from pydantic import BaseModel, ValidationError
from pydantic_core import ErrorType
from psycopg import Error as PsycopgError
from sqlalchemy.exc import StatementError, TimeoutError as PoolTimeoutError

from app.models.jobs import JobRunModel
from app.services.job_types import JobFailureDiagnostics
from app.services.job_error_codes import _JOB_ERROR_CODES
import app.schemas.operator  # noqa: F401  (operator models feed the _validation_fields allowlist in the worker)


RETRYABLE_GENERATION_OUTPUT_ERROR_PREFIXES = (
    "material_synthesis_ungrounded:",
    "material_synthesis_incomplete:",
    "material_synthesis_missing:",
    "material_synthesis_unexpected:",
    "material_synthesis_duplicate:",
    "material_synthesis_invalid_json:",
    "material_synthesis_persist_missing:",
    "material_synthesis_persist_incomplete:",
    "candidate_prompt_leakage_detected:",
    "candidate_prompt_scaffolding_detected:",
)
PERMANENT_GENERATION_ERROR_PREFIXES = (
    "material_synthesis_persist_missing:ai_use_policy",
)
GENERATE_PERSIST_ERROR_PREFIXES = (
    "material_synthesis_persist_",
    "material_synthesis_source_pack_",
    "material_synthesis_placeholder_output",
)


_SEGMENT_CHECKS = (
    "segment_schema_invalid", "segment_message_order_invalid", "segment_span_invalid_or_overlapping",
    "segment_dependency_invalid", "segment_support_verdict_invalid",
    "segment_classification_invalid_output", "segment_classification_failed",
)
_CLASSIFICATION_MARKERS = (
    "not_found", "not_submitted", "unsupported_job_type",
    "gemini_", "openai_", "provider_", "service unavailable", "connection", "dependency",
)
_ERROR_KINDS = frozenset(get_args(ErrorType))
_EMAIL_PROVIDER_ERROR_TYPES = frozenset({
    "validation_error", "invalid_email_address", "missing_required_field", "missing_required_fields",
    "missing_api_key", "invalid_api_key", "rate_limit_exceeded", "daily_quota_exceeded",
    "monthly_quota_exceeded", "application_error", "concurrent_idempotent_requests",
    "idempotency_key_reused", "invalid_idempotent_request", "restricted_api_key",
    "suspended_api_key", "email_above_quota", "invalid_permission", "service_unavailable",
    "resource_locked", "invalid_parameter", "invalid_attachment", "missing_required_parameter",
    "invalid_idempotency_key", "not_found", "method_not_allowed", "HttpClientError", "InternalServerError",
    "AccessDeniedException", "AccountSuspendedException", "SendingPausedException",
    "TooManyRequestsException", "ThrottlingException", "ServiceUnavailable", "MessageRejected",
    "MailFromDomainNotVerifiedException", "BadRequestException", "NotFoundException",
    "LimitExceededException", "AccountSendingPausedException", "unknown",
    "InvalidClientTokenId", "ExpiredTokenException", "ValidationError", "InternalFailure",
    "IncompleteSignature", "MalformedHttpRequestException", "NotAuthorized", "OptInRequired",
    "RequestAbortedException", "RequestEntityTooLargeException", "RequestTimeoutException",
    "UnknownOperationException", "UnrecognizedClientException",
})
_EMAIL_FIELDS = frozenset({"participant_label", "staff_label", "launch_url", "accept_url",
                           "expiry", "org_name", "product_name"})
_EMAIL_DELIVERY_ERRORS = frozenset({
    "reserved_token_invalid", "delivery_not_found", "delivery_job_mismatch", "delivery_terminal",
    "delivery_payload_invalid", "provider_message_conflict",
})
_EMAIL_CHECKS = {
    **{f"{field} is not configured": f"{field}_missing" for field in (
        "AIW_EMAIL_PROVIDER", "AIW_RESEND_API_KEY", "AIW_SES_REGION", "AIW_EMAIL_FROM", "AIW_APP_BASE_URL",
    )},
    "AIW_EMAIL_PROVIDER must be one of:": "AIW_EMAIL_PROVIDER_invalid",
    "AIW_EMAIL_FROM must contain a valid sender email address": "AIW_EMAIL_FROM_invalid",
    "AIW_APP_BASE_URL must be an absolute HTTP(S) URL": "AIW_APP_BASE_URL_invalid",
    "Invalid IPv6 URL": "AIW_APP_BASE_URL_invalid",
    "assessment invite start URL must be relative to AIW_APP_BASE_URL": "assessment_invite_url_invalid",
    "organization invite accept URL must use /invites/accept?token=": "org_invite_url_invalid",
    **{check: check for check in (
        "assessment_launch_token_secret_invalid", "assessment_launch_token_secret_insecure_default",
        "assessment_launch_token_secret_missing", "jwt_active_signing_key_missing",
        "jwt_signing_key_insecure_default", "jwt_signing_key_too_short",
    )},
    "SES invite delivery credentials unavailable: NoCredentialsError": "ses_credentials_missing",
    "SES invite delivery credentials unavailable: PartialCredentialsError": "ses_credentials_incomplete",
    "Resend webhook routing is unavailable for isolated-data tenants": "webhook_routing_unavailable",
    "webhook verification secret is not configured": "webhook_secret_missing",
    "webhook secret may not be empty": "webhook_secret_invalid",
    "unknown email template:": "template_unknown",
    **{f"{template} email template {message}": f"{template}_template_{check}"
       for template in ("assessment_invite", "org_invite")
       for message, check in (
           ("html part is unavailable", "html_unavailable"), ("txt part is unavailable", "txt_unavailable"),
           ("contains an unreplaced placeholder", "unreplaced_placeholder"),
           ("missing variables:", "missing_variables"), ("empty variables:", "empty_variables"),
           ("contract mismatch", "contract_mismatch"),
       )},
}


def email_provider_error_fields(exc: Exception) -> dict[str, int | str]:
    fields = {}
    status = getattr(exc, "provider_status", None)
    if isinstance(status, int) and 400 <= status <= 599:
        fields["provider_status"] = status
    kind = getattr(exc, "provider_error_type", None)
    if kind is not None:
        fields["provider_error_type"] = kind if kind in _EMAIL_PROVIDER_ERROR_TYPES else "unknown"
    return fields


def _email_check_detail(message: str) -> list[str]:
    for prefix, check in _EMAIL_CHECKS.items():
        if message.startswith(prefix):
            parts = [f"email_check={check}"]
            if "_template_" in check:
                fields = sorted(_EMAIL_FIELDS.intersection(re.findall(r"\b[a-z_]+\b", message)))
                if fields:
                    parts.append("email_fields=" + ",".join(fields))
            return parts
    match = re.match(r"worker health is degraded: workers=(\d+), stale_leases=(\d+)$", message)
    return [f"workers={match[1]}", f"stale_leases={match[2]}"] if match else []


def _subclasses(base):
    classes = {base}
    pending = [base]
    while pending:
        for child in pending.pop().__subclasses__():
            if child not in classes:
                classes.add(child)
                pending.append(child)
    return classes


# The retired moves scorer raised these classes; stored job details still name them.
_RETIRED_EXCEPTION_NAMES = frozenset({"MovesModelOutputError", "MovesAdaptivePersistenceError"})


@cache
def _exception_names() -> frozenset[str]:
    # Cache imported classes; stored-detail reads refresh on a miss for later imports.
    return frozenset(cls.__name__ for cls in _subclasses(Exception)) | _RETIRED_EXCEPTION_NAMES


def _validation_fields() -> set[str]:
    # Exclude input keys and fields of data-generated models that are not module definitions.
    return {name for model in _subclasses(BaseModel) if model.__module__.startswith("app.")
            and getattr(sys.modules.get(model.__module__), model.__name__, None) is model
            for name in model.model_fields}


def _validation_detail(path, kind, fields) -> str:
    location = ".".join(str(part) if isinstance(part, int) or part in fields else "*" for part in path)
    return f"{location}:{kind if kind in _ERROR_KINDS else 'unknown'}"


def _message_markers(message: str) -> list[str]:
    prefixes = (*PERMANENT_GENERATION_ERROR_PREFIXES, *RETRYABLE_GENERATION_OUTPUT_ERROR_PREFIXES,
                *GENERATE_PERSIST_ERROR_PREFIXES, *_SEGMENT_CHECKS,
                "parent_score_finalize_failed")
    prefix = max((value for value in prefixes if message.startswith(value)), key=len, default="")
    code = message.partition(":")[0].partition(";")[0]
    if code in _JOB_ERROR_CODES:
        prefix = max((prefix, code), key=len)
    parts = [prefix] if prefix else []
    if prefix in _SEGMENT_CHECKS:
        match = re.match(re.escape(prefix) + r":segment_index=(\d+)\b", message)
        if match:
            parts[0] += f":segment_index={match[1]}"
    if prefix == "segment_message_order_invalid":
        match = re.match(re.escape(prefix) + r"(:kind=(?:missing|extra|duplicate|reordered):message_index=[0-9]+)(?=;|$)", message)
        if match:
            parts[0] += match[1]
    elif prefix == "scoring_protocol_retired":
        # The token is a stored protocol value or unset: a short identifier, never free text. A stored empty
        # value keeps its colon.
        match = re.match(r"scoring_protocol_retired(:[A-Za-z0-9_.-]{0,64})(?=;|$)", message)
        if match:
            parts[0] += match[1]
    elif prefix == "segment_span_invalid_or_overlapping":
        match = re.match(re.escape(parts[0]) + r"(:rule=(?:before_previous_end|not_in_message|ambiguous_match))(?=;|$)", message)
        if match:
            parts[0] += match[1]
    parts.extend(marker for marker in _CLASSIFICATION_MARKERS if marker in message.lower())
    if "budget_exceeded" in message:
        parts.append("budget_exceeded")
    return parts


def _database_error_detail(exc: Exception) -> str:
    # Only known table names, statement kinds, and SQLSTATE may leave this path.
    # Exception messages and parameters can contain candidate content.
    known_tables = JobRunModel.metadata.tables
    original = getattr(exc, "orig", exc)
    sqlstate = getattr(original, "sqlstate", None)
    if not isinstance(sqlstate, str) or not re.fullmatch(r"[0-9A-Z]{5}", sqlstate):
        sqlstate = "unknown"
    table = getattr(getattr(original, "diag", None), "table_name", None)
    if table not in known_tables:
        table = "unknown"
    statement = getattr(exc, "statement", None) or ""
    # Remove comments and literal values before looking for SQL identifiers.
    statement = re.sub(r"--[^\n]*|/\*.*?\*/|'(?:''|[^'])*'", " ", statement, flags=re.DOTALL)
    kind_match = re.match(r"\s*(SELECT|INSERT|UPDATE|DELETE)\b", statement, re.IGNORECASE)
    kind = kind_match.group(1).upper() if kind_match else "unknown"
    if table == "unknown":
        for match in re.finditer(
            r'\b(?:FROM|JOIN|INTO|UPDATE)\s+(?:"?\w+"?\.)?"?(\w+)"?', statement, re.IGNORECASE
        ):
            if match.group(1) in known_tables:
                table = match.group(1)
                break
    return f"table={table}; statement={kind}; sqlstate={sqlstate}"


def job_error_code(exc: Exception) -> str:
    code = str(exc).partition(":")[0].partition(";")[0]
    return code if code in _JOB_ERROR_CODES else type(exc).__name__


def job_log_error(
    message: str, error_code: str | None, error_detail: str | None,
) -> dict[str, str | None]:
    """Keep score codes in logs without changing stored classification or diagnostics."""
    code = job_error_code(RuntimeError(message))
    if code in _JOB_ERROR_CODES:
        detail = None
        if code in {"steps_judge_failed", "steps_cards_call_failed"}:
            dimension = r"(?:description|delegation|discernment|diligence)"
            failure = (r"(?:authentication_failed|tls_verify_failed|cancelled|code_failure|transport_circuit_open|"
                       r"attempt_budget_exhausted|invalid_response|invalid_answer|rate_limited|route_fallback|"
                       r"read_timeout|transport|http_error)")
            pair = f"{dimension}:{failure}"
            match = re.fullmatch(re.escape(code) + f":({pair}(?:,{pair})*)", message)
            if match:
                detail = f"{code}:{match[1]}"[:200]
        return {"error_code": code, "error_detail": detail}
    return {"error_code": error_code, "error_detail": error_detail}


def _log_job_event(
    *,
    event: str,
    job_id: str,
    tenant_id: str,
    job_type: str,
    status: str,
    attempt_count: int | None = None,
    max_attempts: int | None = None,
    error_code: str | None = None,
    error_detail: str | None = None,
    latency_ms: int | None = None,
    request_id: str | None = None,
    delivery_id: str | None = None,
    failure_diagnostics: JobFailureDiagnostics | None = None,
) -> None:
    from app.services.jobs import JOB_TYPES, ERROR_CODE_DATABASE_TIMEOUT, logger, get_request_id

    message = error_detail or ""
    if failure_diagnostics is not None:
        request_id = failure_diagnostics.request_id
        delivery_id = failure_diagnostics.delivery_id
    spec = JOB_TYPES.get(job_type)
    if spec and spec.suppress_log_detail and error_code != ERROR_CODE_DATABASE_TIMEOUT:
        error_detail = None
    elif spec and spec.error_detail_filter:
        error_detail = spec.error_detail_filter(
            error_detail,
            error_code=error_code,
            terminal=status == "failed_permanent",
        )
    if error_detail is not None:
        error_detail = error_detail[:200]
    payload = {
        "event": event,
        "request_id": request_id or get_request_id(),
        "job_id": job_id,
        "tenant_id": tenant_id,
        "job_type": job_type,
        "status": status,
        "attempt_count": attempt_count,
        "max_attempts": max_attempts,
        "error_code": error_code,
        "error_detail": error_detail,
        "latency_ms": latency_ms,
    }
    if job_type == "score" and event in {"job_retry_scheduled", "job_failed_permanent"}:
        payload.update(job_log_error(message, error_code, error_detail))
    if delivery_id is not None:
        payload["delivery_id"] = delivery_id
    logger.info(json.dumps(payload))


def job_error_detail(exc: Exception) -> str:
    from app.services.job_catalog import build_scope_error_detail_rules

    parts = _message_markers(str(exc))
    parts.append(f"error_class={type(exc).__name__}")
    for rule in build_scope_error_detail_rules():
        parts.extend(rule(exc))
    parts.extend(f"{key}={value}" for key, value in email_provider_error_fields(exc).items())
    delivery_error = getattr(exc, "error_class", None)
    if delivery_error in _EMAIL_DELIVERY_ERRORS:
        parts.append(f"delivery_error={delivery_error}")
    parts.extend(_email_check_detail(str(exc)))
    if isinstance(exc, (PsycopgError, StatementError, PoolTimeoutError)):
        parts.append(_database_error_detail(exc))
    validation_error = exc if isinstance(exc, ValidationError) else getattr(exc, "validation_error", None)
    if isinstance(validation_error, ValidationError):
        fields = _validation_fields()
        errors = validation_error.errors(include_input=False, include_context=False, include_url=False)
        parts.append("validation=" + ",".join(_validation_detail(error["loc"], error["type"], fields) for error in errors))
    return "; ".join(parts)


def stored_job_error_detail(detail: str | None) -> str | None:
    """Also protect reads of historical rows written before sanitization."""
    if detail is None:
        return None
    match = re.search(r"(?:^|; )error_class=(\w+)(?:;|$)", detail)
    parts = _message_markers(detail[:match.start()] if match else detail)
    if match:
        names = _exception_names()
        if match[1] not in names:
            _exception_names.cache_clear()
            names = _exception_names()
        parts.append(f"error_class={match[1] if match[1] in names else 'Exception'}")
    if detail.startswith("scoring_evidence_overflow;"):
        match = re.search(r"; (evidence_window_overflow:kept=[0-9]+,dropped=[0-9]+)(?:;|$)", detail)
        if match:
            parts.append(match[1])
    for field, pattern in (("provider_status", r"[45]\d{2}"),
                           ("provider_error_type", "|".join(sorted(_EMAIL_PROVIDER_ERROR_TYPES))),
                           ("delivery_error", "|".join(sorted(_EMAIL_DELIVERY_ERRORS))),
                           ("email_check", "|".join(sorted(set(_EMAIL_CHECKS.values())))),
                           ("workers", r"\d+"), ("stale_leases", r"\d+")):
        match = re.search(rf"(?:^|; ){field}=({pattern})(?:;|$)", detail)
        if match:
            parts.append(f"{field}={match[1]}")
    parts.extend(_email_check_detail(detail))
    match = re.search(r"(?:^|; )email_fields=([a-z_,]+)(?:;|$)", detail)
    if match:
        fields = sorted(_EMAIL_FIELDS.intersection(match[1].split(",")))
        if fields:
            parts.append("email_fields=" + ",".join(fields))
    for field, allowed in (("table", {*JobRunModel.metadata.tables, "unknown"}),
                           ("statement", {"SELECT", "INSERT", "UPDATE", "DELETE", "unknown"})):
        match = re.search(rf"(?:^|; ){field}=(\w+)(?:;|$)", detail)
        if match:
            parts.append(f"{field}={match[1] if match[1] in allowed else 'unknown'}")
    match = re.search(r"(?:^|; )sqlstate=([0-9A-Z]{5}|unknown)(?:;|$)", detail)
    if match:
        parts.append(f"sqlstate={match[1]}")
    if "; validation=" in detail:
        fields = _validation_fields()
        errors = []
        for item in detail.split("; validation=", 1)[1].split(","):
            path, _, kind = item.partition(":")
            location = [int(part) if len(part) <= 4 and part.isascii() and part.isdecimal() else part
                        for part in path.split(".")]
            errors.append(_validation_detail(location, kind, fields))
        parts.append("validation=" + ",".join(errors))
    return "; ".join(parts)
