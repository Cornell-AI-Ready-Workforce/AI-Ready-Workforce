from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db.session import SessionLocal
from app.models.model_calls import LLMAccountingRejectionModel, LLMCallRecordModel
from app.providers.llm_call_context import EXCLUDED_SIM_LLM_CALL_CONTEXT
from app.providers.litellm_provider import LiteLLMProvider
from app.services.org_directory import ensure_organization
from app.repositories.store import store
from app.repositories.tenant_config import get_tenant_config


def _record(
    *,
    record_id: str,
    tenant_id: str,
    model_id: str,
    created_at: datetime,
    cost_usd: Decimal | None,
    cost_source: str | None,
    purpose: str = "candidate_workspace_assistant_turn",
    prompt_tokens: int | None = 100,
    completion_tokens: int | None = 25,
) -> LLMCallRecordModel:
    return LLMCallRecordModel(
        id=record_id,
        tenant_id=tenant_id,
        agent_type="assistant",
        provider="litellm",
        model_id_called=model_id,
        model_id_served=model_id,
        purpose=purpose,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        request_fingerprint=f"request-{record_id}",
        request_params={},
        raw_response_body="{}",
        latency_ms=1,
        cost_usd=cost_usd,
        cost_source=cost_source,
        priced_model_id=model_id if cost_source is not None else None,
        created_at=created_at,
    )


def _rejection(*, rejection_id: str, created_at: datetime) -> LLMAccountingRejectionModel:
    return LLMAccountingRejectionModel(
        id=rejection_id,
        agent_type="assistant",
        provider="litellm",
        model_id_called="chatgpt/gpt-5.2",
        model_id_served="openai.gpt-5.2",
        reason="missing_context",
        created_at=created_at,
    )


@pytest.fixture(autouse=True)
def fixed_today(monkeypatch):
    from app.services import platform_operator_spend

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 11, 3, 2, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(platform_operator_spend, "datetime", Clock)


def _metric(spend="0.0000000000", inputs=0, outputs=0, calls=0, unpriced=0):
    return dict(spend_usd=spend, input_tokens=inputs, output_tokens=outputs,
                calls=calls, unpriced_calls=unpriced)


@pytest.mark.parametrize("scoring_purpose", ["delegation_judge", "deliverables_ledger"])
def test_operator_spend_window_categories_tokens_and_new_york_days(client, operator_headers, scoring_purpose):
    ensure_organization("tenant_b", slug="tenant-b", name="Tenant B")
    def record(key, timestamp, cost, source, purpose, model="gemini/gemini-3.8-flash", tenant="tenant_a", inputs=100, outputs=25):
        return _record(record_id=key, tenant_id=tenant, model_id=model,
                       created_at=datetime.fromisoformat(timestamp), cost_usd=cost,
                       cost_source=source, purpose=purpose, prompt_tokens=inputs, completion_tokens=outputs)

    with SessionLocal() as db:
        db.add_all([
            record("before", "2026-10-27T03:59:59+00:00", Decimal("500"), "provider_reported", "outside"),
            record("first", "2026-10-27T04:00:00+00:00", Decimal("0.1000000001"), "litellm_calculated", "candidate_workspace_assistant_turn"),
            record("dst-first", "2026-11-01T05:30:00+00:00", Decimal("0.2000000002"), "litellm_calculated", scoring_purpose, inputs=20, outputs=30),
            record("dst-second", "2026-11-01T06:30:00+00:00", None, "unpriced", "z_future", model="private/unknown", inputs=None, outputs=7),
            record("late-ny-day", "2026-11-02T04:59:59+00:00", Decimal("1.0"), "provider_reported", "feedback_assistant_chat", model="nto.gemini-3.7-flash", tenant="tenant_b", inputs=5, outputs=None),
            record("legacy", "2026-11-02T05:00:00+00:00", None, None, "legacy-purpose", inputs=None, outputs=None),
            record("last", "2026-11-03T04:59:59+00:00", Decimal("99"), "unpriced", "a_future", model="private/unknown", inputs=None, outputs=None),
            record("after", "2026-11-03T05:00:00+00:00", Decimal("500"), "provider_reported", "outside"),
            _rejection(rejection_id="before-rejection", created_at=datetime(2026, 10, 27, 3, 59, tzinfo=timezone.utc)),
            _rejection(rejection_id="inside-rejection", created_at=datetime(2026, 11, 3, 4, 59, tzinfo=timezone.utc)),
            _rejection(rejection_id="after-rejection", created_at=datetime(2026, 11, 3, 5, tzinfo=timezone.utc)),
        ])
        db.commit()

    response = client.get("/v1/operator/spend?days=7", headers=operator_headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert set(payload) == {"period", "pricing_basis", "categories", "total", "by_category", "by_model", "by_organization", "daily"}
    assert payload["period"] == dict(days=7, from_date="2026-10-27", to_date="2026-11-02", timezone="America/New_York")
    assert payload["pricing_basis"] == "list_price_estimate"
    assert payload["categories"] == ["assistant", "scoring", "feedback", "a_future", "legacy-purpose", "z_future"]
    assert payload["total"] == {**_metric("1.3000000003", 125, 62, 6, 3), "missing_attribution_rejections": 1}
    assert payload["by_category"] == [
        dict(category="feedback", **_metric("1.0000000000", 5, 0, 1)),
        dict(category="scoring", **_metric("0.2000000002", 20, 30, 1)),
        dict(category="assistant", **_metric("0.1000000001", 100, 25, 1)),
        dict(category="a_future", **_metric(calls=1, unpriced=1)),
        dict(category="legacy-purpose", **_metric(calls=1, unpriced=1)),
        dict(category="z_future", **_metric(outputs=7, calls=1, unpriced=1)),
    ]
    assert payload["by_model"] == [
        dict(model_id="gemini/gemini-3.7-flash", **_metric("1.0000000000", 5, 0, 1)),
        dict(model_id="gemini/gemini-3.8-flash", **_metric("0.3000000003", 120, 55, 2)),
        dict(model_id=None, **_metric(outputs=7, calls=3, unpriced=3)),
    ]
    assert payload["by_organization"] == [
        dict(organization_id="tenant_a", slug="tenant-a", name="Tenant A", status="available",
             metric=_metric("0.3000000003", 120, 62, 5, 3), error=None),
        dict(organization_id="tenant_b", slug="tenant-b", name="Tenant B", status="available",
             metric=_metric("1.0000000000", 5, 0, 1), error=None),
    ]
    daily = payload["daily"]
    assert [day["date"] for day in daily] == [f"2026-10-{d}" for d in range(27, 32)] + ["2026-11-01", "2026-11-02"]
    assert daily[0]["total"] == _metric("0.1000000001", 100, 25, 1)
    assert daily[1]["total"] == _metric()
    assert daily[5]["total"] == _metric("1.2000000002", 25, 37, 3, 1)
    assert daily[6]["total"] == _metric(calls=2, unpriced=2)
    assert daily[5]["by_category"]["feedback"] == _metric("1.0000000000", 5, 0, 1)
    assert daily[5]["by_category"]["scoring"] == _metric("0.2000000002", 20, 30, 1)
    for day in daily:
        assert list(day["by_category"]) == payload["categories"]
    assert all(metric == _metric() for metric in daily[1]["by_category"].values())


@pytest.mark.parametrize("days", [30, 90])
def test_operator_spend_accepts_only_supported_windows(client, operator_headers, days):
    response = client.get(f"/v1/operator/spend?days={days}", headers=operator_headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["period"]["days"] == days
    assert len(payload["daily"]) == days
    assert payload["daily"][0]["date"] == (datetime(2026, 11, 2) - timedelta(days=days - 1)).date().isoformat()


@pytest.mark.parametrize("model_id", ["nto.gemini-4-argon", "gemini/gemini-4-argon"])
def test_operator_spend_groups_argon_chat_under_feedback(client, operator_headers, model_id):
    with SessionLocal() as db:
        db.add(_record(record_id="argon-chat", tenant_id="tenant_a", model_id=model_id,
                       created_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
                       cost_usd=Decimal("0.00924"), cost_source="litellm_calculated",
                       purpose="feedback_assistant_chat", prompt_tokens=1000, completion_tokens=300))
        db.commit()

    response = client.get("/v1/operator/spend", headers=operator_headers)

    assert response.status_code == 200, response.text
    metric = _metric("0.0092400000", 1000, 300, 1)
    assert response.json()["by_category"] == [dict(category="feedback", **metric)]
    assert response.json()["by_model"] == [dict(model_id="gemini/gemini-4-argon", **metric)]


@pytest.mark.parametrize("days", ["31", "0", "-7", "abc", "7.5"])
def test_operator_spend_rejects_invalid_windows(client, operator_headers, days):
    assert client.get(f"/v1/operator/spend?days={days}", headers=operator_headers).status_code == 422


def test_operator_spend_reads_dedicated_tenant_through_platform_engine(
    client,
    operator_headers,
) -> None:
    current = get_tenant_config("tenant_a")
    store.tenant_configs["tenant_a"] = current.model_copy(
        update={"isolation_tier": "dedicated"}
    ).model_dump(mode="json")
    with SessionLocal() as db:
        db.add(
            _record(
                record_id="dedicated-priced-cost",
                tenant_id="tenant_a",
                model_id="openai/gpt-5.2",
                created_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
                cost_usd=Decimal("0.2500000000"),
                cost_source="provider_reported",
            )
        )
        db.commit()

    response = client.get("/v1/operator/spend", headers=operator_headers)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total"]["spend_usd"] == "0.2500000000"
    assert payload["by_organization"] == [
        {
            "organization_id": "tenant_a",
            "slug": "tenant-a",
            "name": "Tenant A",
            "status": "available",
            "metric": _metric("0.2500000000", 100, 25, 1),
            "error": None,
        }
    ]


def test_operator_spend_serializes_small_decimal_without_exponent(
    client,
    operator_headers,
) -> None:
    with SessionLocal() as db:
        db.add(
            _record(
                record_id="minimum-priced-cost",
                tenant_id="tenant_a",
                model_id="openai/gpt-5.2",
                created_at=datetime(2026, 11, 1, tzinfo=timezone.utc),
                cost_usd=Decimal("0.0000000001"),
                cost_source="provider_reported",
            )
        )
        db.commit()

    response = client.get("/v1/operator/spend", headers=operator_headers)

    assert response.status_code == 200, response.text
    assert response.json()["total"]["spend_usd"] == "0.0000000001"


def test_operator_spend_empty_state_zero_fills_default_window(client, operator_headers):
    response = client.get("/v1/operator/spend", headers=operator_headers)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["period"] == dict(days=30, from_date="2026-10-04", to_date="2026-11-02", timezone="America/New_York")
    assert payload["total"] == {**_metric(), "missing_attribution_rejections": 0}
    assert payload["categories"] == payload["by_category"] == payload["by_model"] == []
    assert len(payload["daily"]) == 30
    assert all(day["total"] == _metric() and day["by_category"] == {} for day in payload["daily"])
    assert payload["by_organization"][0]["metric"] == _metric()


def test_operator_spend_excludes_explicit_sim_accounting_context(
    client,
    operator_headers,
) -> None:
    provider = LiteLLMProvider(
        agent_type="assistant",
        model_override="chatgpt/gpt-5.2",
        completion_fn=lambda **_kwargs: {
            "model": "gpt-5.2-2025-12-11",
            "choices": [{"message": {"content": "sim-only response"}}],
            "usage": {
                "prompt_tokens": 100,
                "completion_tokens": 25,
                "total_tokens": 125,
            },
            "_hidden_params": {"response_cost": "99.50"},
        },
        available_models={"openai.gpt-5.2"},
        resolved_models_by_supported={
            "chatgpt/gpt-5.2": "openai.gpt-5.2"
        },
    )

    provider.contextual_hint(
        "Excluded simulation call.",
        context=EXCLUDED_SIM_LLM_CALL_CONTEXT,
    )
    response = client.get("/v1/operator/spend", headers=operator_headers)

    assert response.status_code == 200, response.text
    assert response.json()["total"] == {
        **_metric(),
        "missing_attribution_rejections": 0,
    }
    with SessionLocal() as db:
        assert db.execute(select(LLMCallRecordModel)).scalars().all() == []


def test_operator_spend_rejects_tenant_principal_explicitly(
    client,
    admin_headers,
) -> None:
    response = client.get("/v1/operator/spend", headers=admin_headers)

    assert response.status_code == 403
    assert response.json()["detail"] == "Forbidden"
    assert response.json()["error_code"] == "forbidden"


def test_operator_spend_returns_sanitized_explicit_failure(
    client,
    operator_headers,
    monkeypatch,
) -> None:
    from app.services import platform_operator_spend

    monkeypatch.setattr(
        platform_operator_spend,
        "count_missing_llm_call_context_rejections",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("private database cause")),
    )

    response = client.get("/v1/operator/spend", headers=operator_headers)

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Operator spend data is temporarily unavailable."
    )
    assert "private database cause" not in response.text


def test_operator_spend_writes_per_tenant_operator_audit_events(
    client,
    operator_headers,
) -> None:
    response = client.get(
        "/v1/operator/spend",
        headers={**operator_headers, "X-Request-Id": "operator-spend-1"},
    )

    assert response.status_code == 200, response.text
    from app.models.events import PlatformOperatorAuditLogModel

    with SessionLocal() as db:
        rows = (
            db.execute(
                select(PlatformOperatorAuditLogModel).where(
                    PlatformOperatorAuditLogModel.action
                    == "operator_tenant_spend_read"
                )
            )
            .scalars()
            .all()
        )
    assert [(row.target_tenant_id, row.outcome) for row in rows] == [
        ("tenant_a", "success")
    ]
    assert rows[0].request_id == "operator-spend-1"


@pytest.mark.parametrize("routing_error", [False, True])
def test_operator_spend_keeps_partial_tenant_failure_explicit(client, operator_headers, monkeypatch, routing_error):
    from app.db.router import TenantRoutingError
    from app.services import platform_operator_spend
    ensure_organization("tenant_b", slug="tenant-b", name="Tenant B")
    original = platform_operator_spend.read_operator_tenant_spend
    def read(tenant_id, **kwargs):
        if tenant_id == "tenant_b":
            raise (TenantRoutingError("private cause") if routing_error else RuntimeError("private cause"))
        return original(tenant_id, **kwargs)
    monkeypatch.setattr(platform_operator_spend, "read_operator_tenant_spend", read)
    response = client.get("/v1/operator/spend", headers=operator_headers)
    assert response.status_code == 200, response.text
    assert response.json()["by_organization"][1] == dict(
        organization_id="tenant_b", slug="tenant-b", name="Tenant B", status="error", metric=None,
        error=dict(code="tenant_routing_failed" if routing_error else "tenant_spend_read_failed", detail="Tenant spend data is unavailable."))
    assert "private cause" not in response.text


def test_sqlite_spend_buckets_follow_dst_without_loading_records(monkeypatch):
    from app.services import platform_operator_spend
    engine = create_engine("sqlite://")
    LLMCallRecordModel.__table__.create(engine)
    factory = sessionmaker(engine)
    monkeypatch.setattr(platform_operator_spend, "get_session_for_tenant", lambda _tenant_id: factory())
    with factory() as db:
        # 04:30Z is 00:30 EDT; a fixed UTC-5 offset would move it to Oct 31.
        for key, tenant, hour in [("edt-midnight", "tenant_a", 4), ("first", "tenant_a", 5), ("second", "tenant_a", 6),
                                  ("foreign", "tenant_b", 5)]:
            db.add(_record(record_id=key, tenant_id=tenant, model_id="gemini/gemini-3.8-flash",
                           created_at=datetime(2026, 11, 1, hour, 30, tzinfo=timezone.utc),
                           cost_usd=Decimal("0.5"), cost_source="litellm_calculated"))
        db.add(_record(record_id="utc-next-day", tenant_id="tenant_a", model_id="gemini/gemini-3.8-flash",
                       created_at=datetime(2026, 11, 2, 4, 30, tzinfo=timezone.utc),
                       cost_usd=Decimal("0.5"), cost_source="litellm_calculated"))
        db.commit()
    try:
        spend = platform_operator_spend.read_operator_tenant_spend(
            "tenant_a", from_date=datetime(2026, 11, 1).date(), to_date=datetime(2026, 11, 2).date())
        assert spend.total.spend_usd == Decimal("2.0")
        assert spend.total.calls == 4
        assert spend.daily[datetime(2026, 11, 1).date()].calls == 4
        assert datetime(2026, 11, 2).date() not in spend.daily
    finally:
        engine.dispose()
