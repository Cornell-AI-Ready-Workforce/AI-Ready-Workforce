from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy import case, func, select, text, update

from app.core.principal_context import PrincipalContext, get_current_principal, with_principal
from app.db.router import get_session_for_tenant
from app.db.session import SessionLocal
from app.models.model_calls import LLMAccountingRejectionModel, LLMCallRecordModel
from app.models.entities import ScoreRunModel
from app.providers.llm_call_context import LLMCallContext


PROMPT_MESSAGES_REQUEST_PARAM = "prompt_messages"


def request_params_with_prompt_messages(
    request_params: dict[str, object],
    messages: object,
) -> dict[str, object]:
    return {
        **request_params,
        PROMPT_MESSAGES_REQUEST_PARAM: messages,
    }


def replay_request_params(request_params: dict[str, object]) -> dict[str, object]:
    return {
        key: value
        for key, value in request_params.items()
        if key != PROMPT_MESSAGES_REQUEST_PARAM
    }


class RawContentPurged(LookupError):
    """A replay body was recorded but has since been purged (explicit cache-miss).

    Subclasses ``LookupError`` so callers that only distinguish "not available"
    can catch the base, while replay-honesty callers catch this to report the
    difference between *purged* and *never recorded* (WS10 A2, rule 6).
    """


@dataclass(frozen=True)
class LLMUsageBucket:
    agent_type: str
    total_calls: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _token(value: int | None) -> int:
    return value if isinstance(value, int) and value >= 0 else 0


def _tenant_principal_scope(tenant_id: str) -> AbstractContextManager[None]:
    principal = get_current_principal()
    if principal is not None:
        if not isinstance(principal, PrincipalContext) or principal.tenant_id != tenant_id:
            raise ValueError("Model call recording requires a principal for the call's tenant")
        return nullcontext()
    return with_principal(
        PrincipalContext(
            tenant_id=tenant_id,
            user_id="llm-call-recorder",
            actor_type="worker",
            roles=("worker",),
        )
    )


def record_missing_llm_call_context(
    *,
    agent_type: str,
    provider: str,
    model_id_called: str,
    model_id_served: str,
) -> None:
    """Durably count an invocation rejected before any provider request."""

    with SessionLocal() as db:
        db.add(
            LLMAccountingRejectionModel(
                id=str(uuid4()),
                agent_type=agent_type,
                provider=provider,
                model_id_called=model_id_called,
                model_id_served=model_id_served,
                reason="missing_context",
                created_at=_now(),
            )
        )
        db.commit()


def count_missing_llm_call_context_rejections(*, start_at: datetime, end_at: datetime) -> int:
    """Count GLOBAL_SHARED pre-provider rejections inside a half-open window."""

    with SessionLocal() as db:
        return db.execute(
            select(func.count()).select_from(LLMAccountingRejectionModel).where(
                LLMAccountingRejectionModel.reason == "missing_context",
                LLMAccountingRejectionModel.created_at >= start_at,
                LLMAccountingRejectionModel.created_at < end_at,
            )
        ).scalar_one()


def record_llm_call(
    *,
    agent_type: str,
    provider: str,
    model_id_called: str,
    model_id_served: str,
    context: LLMCallContext,
    request_fingerprint: str,
    request_params: dict[str, object],
    raw_response_body: str,
    latency_ms: int,
    first_chunk_ms: int | None = None,
    first_output_ms: int | None = None,
    cached_tokens: int | None = None,
    reasoning_tokens: int | None = None,
    stage: str | None = None,
    finish_reason: str | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    total_tokens: int | None = None,
    cost_usd: Decimal | None = None,
    cost_source: str = "unpriced",
    priced_model_id: str | None = None,
    pricing_catalog_version: str | None = None,
    gateway_call_id: str | None = None,
    upstream_response_id: str | None = None,
    gateway_duration_ms: int | None = None,
    gateway_overhead_ms: int | None = None,
    gateway_attempted_retries: int | None = None,
    gateway_attempted_fallbacks: int | None = None,
    upstream_model: str | None = None,
    hedge_role: str | None = None,
    winner: bool | None = None,
    thought_heading: str | None = None,
) -> None:
    with _tenant_principal_scope(context.tenant_id), get_session_for_tenant(context.tenant_id) as db:
        if db.get_bind().dialect.name == "postgresql":
            db.execute(
                text("SELECT set_config('app.current_tenant_id', :v, true)"),
                {"v": context.tenant_id},
            )
        call_ordinal: int | None = None
        if context.score_run_id is not None:
            # SELECT ... FOR UPDATE on the owning run serializes concurrent
            # recorders so ``MAX(call_ordinal)+1`` stays gap-free under contention.
            db.execute(
                select(ScoreRunModel.id)
                .where(ScoreRunModel.tenant_id == context.tenant_id)
                .where(ScoreRunModel.id == context.score_run_id)
                .with_for_update()
            ).scalar_one_or_none()
            current_max = db.execute(
                select(func.max(LLMCallRecordModel.call_ordinal)).where(
                    LLMCallRecordModel.tenant_id == context.tenant_id,
                    LLMCallRecordModel.score_run_id == context.score_run_id,
                )
            ).scalar()
            call_ordinal = int(current_max) + 1 if current_max is not None else 0
        db.add(
            LLMCallRecordModel(
                id=str(uuid4()),
                tenant_id=context.tenant_id,
                agent_type=agent_type,
                provider=provider,
                model_id_called=model_id_called,
                model_id_served=model_id_served,
                purpose=context.purpose,
                session_id=context.session_id,
                job_id=context.job_id,
                case_id=context.case_id,
                case_version=context.case_version,
                rubric_version=context.rubric_version,
                scorer_version=context.scorer_version,
                prompt_pack_version=context.prompt_pack_version,
                request_fingerprint=request_fingerprint,
                request_params=request_params,
                score_run_id=context.score_run_id,
                dimension=context.dimension,
                assistant_turn_id=context.assistant_turn_id,
                request_message_id=context.request_message_id,
                step_index=context.step_index,
                tool_invocation_id=context.tool_invocation_id,
                call_ordinal=call_ordinal,
                raw_response_body=raw_response_body,
                finish_reason=finish_reason,
                latency_ms=max(1, int(latency_ms)),
                first_chunk_ms=first_chunk_ms,
                first_output_ms=first_output_ms,
                cached_tokens=cached_tokens,
                reasoning_tokens=reasoning_tokens,
                stage=stage,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                cost_usd=cost_usd,
                cost_source=cost_source,
                priced_model_id=priced_model_id,
                pricing_catalog_version=pricing_catalog_version,
                gateway_call_id=gateway_call_id,
                upstream_response_id=upstream_response_id,
                gateway_duration_ms=gateway_duration_ms,
                gateway_overhead_ms=gateway_overhead_ms,
                gateway_attempted_retries=gateway_attempted_retries,
                gateway_attempted_fallbacks=gateway_attempted_fallbacks,
                upstream_model=upstream_model,
                hedge_role=hedge_role,
                winner=winner,
                thought_heading=thought_heading,
                created_at=_now(),
            )
        )
        db.commit()


def link_llm_call_tool_invocation(context: LLMCallContext) -> None:
    # The provider records the call before the service creates its tool invocation.
    with _tenant_principal_scope(context.tenant_id), get_session_for_tenant(context.tenant_id) as db:
        db.execute(update(LLMCallRecordModel).where(
            LLMCallRecordModel.tenant_id == context.tenant_id,
            LLMCallRecordModel.session_id == context.session_id,
            LLMCallRecordModel.assistant_turn_id == context.assistant_turn_id,
            LLMCallRecordModel.request_message_id == context.request_message_id,
            LLMCallRecordModel.step_index == context.step_index,
        ).values(tool_invocation_id=context.tool_invocation_id))
        db.commit()


def usage_by_agent_for_session(*, tenant_id: str, session_id: str) -> list[LLMUsageBucket]:
    prompt_tokens_expr = case(
        (LLMCallRecordModel.prompt_tokens >= 0, LLMCallRecordModel.prompt_tokens),
        else_=0,
    )
    completion_tokens_expr = case(
        (LLMCallRecordModel.completion_tokens >= 0, LLMCallRecordModel.completion_tokens),
        else_=0,
    )
    total_tokens_expr = case(
        (LLMCallRecordModel.total_tokens >= 0, LLMCallRecordModel.total_tokens),
        else_=prompt_tokens_expr + completion_tokens_expr,
    )
    with get_session_for_tenant(tenant_id) as db:
        rows = (
            db.execute(
                select(
                    LLMCallRecordModel.agent_type,
                    func.count().label("total_calls"),
                    func.coalesce(func.sum(prompt_tokens_expr), 0).label("prompt_tokens"),
                    func.coalesce(func.sum(completion_tokens_expr), 0).label("completion_tokens"),
                    func.coalesce(func.sum(total_tokens_expr), 0).label("total_tokens"),
                )
                .where(
                    LLMCallRecordModel.tenant_id == tenant_id,
                    LLMCallRecordModel.session_id == session_id,
                )
                .group_by(LLMCallRecordModel.agent_type)
                .order_by(LLMCallRecordModel.agent_type.asc())
            )
            .all()
        )

    return [
        LLMUsageBucket(
            agent_type=row.agent_type,
            total_calls=_token(row.total_calls),
            prompt_tokens=_token(row.prompt_tokens),
            completion_tokens=_token(row.completion_tokens),
            total_tokens=_token(row.total_tokens),
        )
        for row in rows
    ]


def count_retained_raw_bodies_for_session(db: Any, *, tenant_id: str, session_id: str) -> int:
    rows = db.execute(
        select(
            LLMCallRecordModel.raw_response_body,
            LLMCallRecordModel.request_params,
        ).where(
            LLMCallRecordModel.tenant_id == tenant_id,
            LLMCallRecordModel.session_id == session_id,
        )
    ).all()
    return sum(
        1
        for raw_response_body, request_params in rows
        if raw_response_body
        or (
            isinstance(request_params, dict)
            and PROMPT_MESSAGES_REQUEST_PARAM in request_params
        )
    )


def read_raw_response_body_for_replay(*, tenant_id: str, record_id: str) -> str:
    """Return a recorded LLM body for same-scorer replay.

    Raises ``RawContentPurged`` when the body was cleared by retention (an
    explicit cache-miss, never a silent empty string) and ``LookupError`` when
    no such record exists. WS10 A2 criterion 4 / rule 6.
    """
    with get_session_for_tenant(tenant_id) as db:
        row = db.execute(
            select(LLMCallRecordModel).where(
                LLMCallRecordModel.tenant_id == tenant_id,
                LLMCallRecordModel.id == record_id,
            )
        ).scalar_one_or_none()
    if row is None:
        raise LookupError(f"no llm_call_record {record_id!r} for tenant {tenant_id!r}")
    if row.raw_body_purged_at is not None:
        raise RawContentPurged(
            f"llm_call_record {record_id!r} raw body purged at {row.raw_body_purged_at.isoformat()}"
        )
    return row.raw_response_body


def purge_raw_bodies_for_session(db: Any, *, tenant_id: str, session_id: str) -> int:
    """Clear the session's raw bodies in the caller's transaction."""
    purged_at = _now()
    rows = (
        db.execute(
            select(LLMCallRecordModel).where(
                LLMCallRecordModel.tenant_id == tenant_id,
                LLMCallRecordModel.session_id == session_id,
            )
        )
        .scalars()
        .all()
    )
    retained_rows = [
        row
        for row in rows
        if row.raw_response_body
        or row.thought_heading is not None
        or (
            isinstance(row.request_params, dict)
            and PROMPT_MESSAGES_REQUEST_PARAM in row.request_params
        )
    ]
    for row in retained_rows:
        row.raw_response_body = ""
        row.thought_heading = None
        row.request_params = replay_request_params(row.request_params or {})
        row.raw_body_purged_at = purged_at
    return len(retained_rows)
