from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import Date, case, cast, func, or_, select

from app.core.principal_context import (
    PlatformOperatorContext,
    PrincipalContext,
    with_principal,
)
from app.db.router import TenantRoutingError, get_session_for_tenant
from app.models.model_calls import LLMCallRecordModel
from app.providers.model_catalog import MODEL_ID_ALIASES
from app.schemas.operator import (
    OperatorSpendByCategory,
    OperatorSpendMetric,
    OperatorSpendPeriod,
    OperatorSpendByModel,
    OperatorSpendByOrganization,
    OperatorSpendDaily,
    OperatorSpendResponse,
    OperatorSpendTotal,
    OperatorTenantReadError,
)
from app.db.llm_call_records import (
    count_missing_llm_call_context_rejections,
)
from app.services.org_directory import list_organizations
from app.db.platform_operator_audit import append_platform_operator_audit


logger = logging.getLogger("aiw.platform_operator_spend")


class OperatorSpendUnavailableError(RuntimeError):
    """The platform spend response could not be produced honestly."""


SPEND_TIMEZONE = ZoneInfo("America/New_York")
CATEGORY_ORDER = ("assistant", "scoring", "feedback", "transcription", "generation")
PURPOSE_CATEGORIES = {
    "candidate_workspace_assistant_turn": "assistant",
    "assistant_hint": "assistant",
    "score_dimension": "scoring",
    "score_holistic": "scoring",
    "score_adaptive_flexibility": "scoring",
    "score_guidance_uptake": "scoring",
    "adaptive_flexibility_judge": "scoring",
    "move_classifier": "scoring",
    "move_input_attribution": "scoring",
    "judgment_annotations": "scoring",
    "candidate_strength_repair": "scoring",
    "deliverables_judge": "scoring",
    "deliverables_ledger": "scoring",
    "delegation_judge": "scoring",
    "description_judge": "scoring",
    "discernment_judge": "scoring",
    "diligence_judge": "scoring",
    "steps_judge": "scoring",
    "feedback_assistant_cards": "feedback",
    "feedback_assistant_tip_check": "feedback",
    "feedback_assistant_tip_repair": "feedback",
    "steps_cards": "feedback",
    "feedback_assistant_chat": "feedback",
    "candidate_debrief_summary": "feedback",
    "workspace_dictation": "transcription",
    "oral_response_transcription": "transcription",
    "generate_variant_briefs": "generation",
    "generate_rubric_dimensions": "generation",
    "research_segments": "generation",
}


@dataclass
class _Metric:
    spend_usd: Decimal = Decimal("0")
    input_tokens: int = 0
    output_tokens: int = 0
    calls: int = 0
    unpriced_calls: int = 0

    def merge(self, other: _Metric) -> None:
        self.spend_usd += other.spend_usd
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.calls += other.calls
        self.unpriced_calls += other.unpriced_calls


@dataclass
class _TenantSpend:
    total: _Metric
    by_model: dict[str | None, _Metric]
    by_category: dict[str, _Metric]
    daily: dict[date, _Metric]
    daily_by_category: dict[tuple[date, str], _Metric]


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, SPEND_TIMEZONE).astimezone(timezone.utc)


def read_operator_tenant_spend(tenant_id: str, *, from_date: date, to_date: date) -> _TenantSpend:
    """Aggregate one tenant's calls in SQL through its routed data plane."""
    import litellm

    record = LLMCallRecordModel
    start_at, end_at = _day_start(from_date), _day_start(to_date + timedelta(days=1))
    with get_session_for_tenant(tenant_id) as db:
        if db.get_bind().dialect.name == "sqlite":
            # SQLite lacks IANA timezones. UTC boundaries retain DST's 23/25-hour
            # days while the bounded CASE still groups and sums inside SQL.
            day = case(*[
                (record.created_at < _day_start(from_date + timedelta(days=i + 1)),
                 (from_date + timedelta(days=i)).isoformat())
                for i in range((to_date - from_date).days + 1)
            ])
        else:
            day = cast(func.timezone("America/New_York", record.created_at), Date)
        unpriced = or_(record.cost_source == "unpriced", record.cost_usd.is_(None))
        rows = db.execute(
            select(
                day.label("day"), record.purpose, record.priced_model_id,
                func.sum(case((unpriced, 0), else_=record.cost_usd), type_=record.cost_usd.type),
                func.coalesce(func.sum(record.prompt_tokens), 0),
                func.coalesce(func.sum(record.completion_tokens), 0),
                func.count(), func.sum(case((unpriced, 1), else_=0)),
            ).where(
                record.tenant_id == tenant_id,
                record.created_at >= start_at,
                record.created_at < end_at,
            ).group_by(day, record.purpose, record.priced_model_id)
        ).all()

    aliases = {alias: canonical for canonical, names in MODEL_ID_ALIASES.items() for alias in names}
    spend = _TenantSpend(_Metric(), {}, {}, {}, {})
    for day, purpose, model_id, cost, inputs, outputs, calls, unpriced_calls in rows:
        if isinstance(day, str):
            day = date.fromisoformat(day)
        category = PURPOSE_CATEGORIES.get(purpose, purpose)
        model_id = aliases.get(model_id, model_id if model_id in litellm.model_cost else None)
        metric = _Metric(cost, inputs, outputs, calls, unpriced_calls)
        spend.total.merge(metric)
        spend.by_model.setdefault(model_id, _Metric()).merge(metric)
        spend.by_category.setdefault(category, _Metric()).merge(metric)
        spend.daily.setdefault(day, _Metric()).merge(metric)
        spend.daily_by_category.setdefault((day, category), _Metric()).merge(metric)
    return spend


def _unavailable_organization(
    *,
    organization_id: str,
    slug: str,
    name: str,
    code: str,
    detail: str,
) -> OperatorSpendByOrganization:
    return OperatorSpendByOrganization(
        organization_id=organization_id,
        slug=slug,
        name=name,
        status="error",
        error=OperatorTenantReadError(code=code, detail=detail),
    )


def _read_organization(
    *,
    operator: PlatformOperatorContext,
    organization_id: str,
    slug: str,
    name: str,
    from_date: date,
    to_date: date,
) -> tuple[OperatorSpendByOrganization, _TenantSpend | None]:
    delegated = PrincipalContext(
        tenant_id=organization_id,
        user_id=operator.subject,
        actor_type="staff",
    )
    try:
        with with_principal(delegated):
            spend = read_operator_tenant_spend(organization_id, from_date=from_date, to_date=to_date)
        return (
            OperatorSpendByOrganization(
                organization_id=organization_id,
                slug=slug,
                name=name,
                status="available",
                metric=OperatorSpendMetric(**asdict(spend.total)),
            ),
            spend,
        )
    except TenantRoutingError:
        return (
            _unavailable_organization(
                organization_id=organization_id,
                slug=slug,
                name=name,
                code="tenant_routing_failed",
                detail="Tenant spend data is unavailable.",
            ),
            None,
        )
    except Exception as exc:
        logger.warning(
            "operator tenant spend read failed tenant_id=%s error_type=%s",
            organization_id,
            type(exc).__name__,
        )
        return (
            _unavailable_organization(
                organization_id=organization_id,
                slug=slug,
                name=name,
                code="tenant_spend_read_failed",
                detail="Tenant spend data is unavailable.",
            ),
            None,
        )


def build_operator_spend_rollup(
    *,
    operator: PlatformOperatorContext,
    days: int = 30,
) -> OperatorSpendResponse:
    to_date = datetime.now(SPEND_TIMEZONE).date()
    from_date = to_date - timedelta(days=days - 1)
    total = _Metric()
    by_model: dict[str | None, _Metric] = {}
    by_category: dict[str, _Metric] = {}
    daily: dict[date, _Metric] = {}
    daily_by_category: dict[tuple[date, str], _Metric] = {}
    organizations: list[OperatorSpendByOrganization] = []

    try:
        for organization in list_organizations():
            item, tenant_spend = _read_organization(
                operator=operator,
                organization_id=organization.organization_id,
                slug=organization.slug,
                name=organization.name,
                from_date=from_date,
                to_date=to_date,
            )
            append_platform_operator_audit(
                actor_subject=operator.subject,
                action="operator_tenant_spend_read",
                outcome="success" if item.status == "available" else item.status,
                target_tenant_id=organization.organization_id,
            )
            organizations.append(item)
            if tenant_spend is None:
                continue
            total.merge(tenant_spend.total)
            for target, source in (
                (by_model, tenant_spend.by_model),
                (by_category, tenant_spend.by_category),
                (daily, tenant_spend.daily),
                (daily_by_category, tenant_spend.daily_by_category),
            ):
                for key, metric in source.items():
                    target.setdefault(key, _Metric()).merge(metric)

        rejections = count_missing_llm_call_context_rejections(
            start_at=_day_start(from_date), end_at=_day_start(to_date + timedelta(days=1)),
        )
    except Exception as exc:
        logger.warning(
            "operator spend rollup failed error_type=%s",
            type(exc).__name__,
        )
        raise OperatorSpendUnavailableError from exc

    categories = [key for key in CATEGORY_ORDER if key in by_category] + sorted(by_category.keys() - CATEGORY_ORDER)
    return OperatorSpendResponse(
        period=OperatorSpendPeriod(days=days, from_date=from_date, to_date=to_date),
        categories=categories,
        total=OperatorSpendTotal(**asdict(total), missing_attribution_rejections=rejections),
        by_category=[
            OperatorSpendByCategory(category=category, **asdict(metric))
            for category, metric in sorted(by_category.items(), key=lambda item: (-item[1].spend_usd, item[0]))
        ],
        by_model=[
            OperatorSpendByModel(model_id=model_id, **asdict(metric))
            for model_id, metric in sorted(by_model.items(), key=lambda item: (-item[1].spend_usd, item[0] or ""))
        ],
        by_organization=organizations,
        daily=[
            OperatorSpendDaily(
                date=day,
                total=OperatorSpendMetric(**asdict(daily.get(day, _Metric()))),
                by_category={
                    category: OperatorSpendMetric(**asdict(daily_by_category.get((day, category), _Metric())))
                    for category in categories
                },
            )
            for day in (from_date + timedelta(days=i) for i in range(days))
        ],
    )
