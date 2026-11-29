"""TenantAIPolicy is the contract for tenant_configs.ai_policy: the save refuses, the resolver never falls back."""

from __future__ import annotations

import sys

import pytest
from sqlalchemy import text

from app.db.session import SessionLocal
from app.providers.registry import get_assistant_provider, invalidate_tenant_provider_cache
from app.providers.tenant_ai_policy import TenantAIPolicyInvalidError, resolve_ai_policy
from app.repositories.tenant_config import get_tenant_config
from app.services.job_errors import job_error_code, job_error_detail
from app.services.org_directory import ensure_organization
from prompt_lab_fixtures import fixture_runtime
from scripts.migrate_tenant_to_isolated import main as migrate_main
from scripts.prompt_lab.errors import LabError

SECRET = "s3cr3t-value"


def _put(client, headers, ai_policy):
    return client.put("/v1/admin/tenant/config", headers=headers, json={"ai_policy": ai_policy})


def _plant(raw: str) -> None:
    with SessionLocal() as db:
        db.execute(text("UPDATE tenant_configs SET ai_policy = CAST(:raw AS json) WHERE tenant_id = 'tenant_a'"), {"raw": raw})
        db.commit()


@pytest.fixture
def planted(client):
    # tenant_b keeps the seeded {} and must still resolve; the client fixture wipes both tenants.
    ensure_organization("tenant_b")
    try:
        yield _plant
    finally:
        _plant("{}")
        invalidate_tenant_provider_cache("tenant_a")


@pytest.mark.parametrize("ai_policy", [
    {},
    {"model_provider": "litellm"},
    {"model_provider": "smoke"},
    {"model_id": "anthropic/claude-opus-4-6"},
    {"reasoning_effort": "xhigh"},
    {"thinking_budget_tokens": 1},
    {"thinking_budget_tokens": 128_000},
    {"model_id": None},
])
def test_save_accepts_each_typed_key(client, admin_headers, ai_policy):
    response = _put(client, admin_headers, ai_policy)
    assert response.status_code == 200, response.text
    assert response.json()["ai_policy"] == {key: value for key, value in ai_policy.items() if value is not None}


@pytest.mark.parametrize("ai_policy", [
    {"model_provider": "openai"},
    {"model_id": ""},
    {"model_id": "   "},
    {"model_id": "\u001f"},
    {"model_id": "m" * 201},
    {"model_id": 5},
    {"reasoning_effort": "max"},
    {"thinking_budget_tokens": 0},
    {"thinking_budget_tokens": 128_001},
    {"thinking_budget_tokens": "2048"},
    {"thinking_budget_tokens": True},
    {"prompt_pack_version": "v2"},
    {"model": "anthropic/claude-opus-4-6"},
])
def test_save_refuses_unknown_and_mistyped_keys(client, admin_headers, ai_policy):
    before = client.get("/v1/admin/tenant/config", headers=admin_headers).json()
    response = _put(client, admin_headers, ai_policy)
    assert response.status_code == 422
    assert response.json()["error_code"] == "validation_error"
    after = client.get("/v1/admin/tenant/config", headers=admin_headers).json()
    assert (after["config_version"], after["ai_policy"]) == (before["config_version"], before["ai_policy"])


@pytest.mark.parametrize(("raw", "detail"), [
    ('{"model_id": 5, "secret_note": "s3cr3t-value", "other_note": 1}', "keys=model_id;unknown_keys=2"),
    ('{"thinking_budget_tokens": "2048"}', "keys=thinking_budget_tokens;unknown_keys=0"),
    ('{"model_id": "  "}', "keys=model_id;unknown_keys=0"),
    ('{"model_id": "\\u001f"}', "keys=model_id;unknown_keys=0"),
])
def test_resolver_refuses_a_stored_value_that_fails_the_model(client, planted, raw, detail):
    planted(raw)
    with pytest.raises(TenantAIPolicyInvalidError) as caught:
        resolve_ai_policy("tenant_a")
    assert str(caught.value) == f"tenant_ai_policy_invalid:tenant_a:{detail}"
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    invalidate_tenant_provider_cache("tenant_a")
    with pytest.raises(TenantAIPolicyInvalidError, match="^tenant_ai_policy_invalid:tenant_a:"):
        get_assistant_provider(tenant_id="tenant_a")
    assert resolve_ai_policy("tenant_b").tenant_id == "tenant_b"
    assert job_error_code(caught.value) == "tenant_ai_policy_invalid"
    job_detail = job_error_detail(caught.value)
    assert job_detail.startswith("tenant_ai_policy_invalid; error_class=TenantAIPolicyInvalidError")
    assert "secret_note" not in job_detail and SECRET not in job_detail


@pytest.mark.parametrize("raw", ['["s3cr3t-value"]', '"s3cr3t-value"', "null"])
def test_every_row_reader_refuses_a_non_object_without_its_value(client, planted, capsys, monkeypatch, raw):
    planted(raw)
    with pytest.raises(TenantAIPolicyInvalidError) as caught:
        get_tenant_config("tenant_a")
    assert str(caught.value) == "tenant_ai_policy_invalid:tenant_a:not_an_object"
    with pytest.raises(TenantAIPolicyInvalidError, match="^tenant_ai_policy_invalid:tenant_a:not_an_object$"):
        resolve_ai_policy("tenant_a")
    assert resolve_ai_policy("tenant_b").tenant_id == "tenant_b"
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["migrate", "--tenant-id", "tenant_a", "--connection-url", "sqlite://", "--dry-run"])
    assert migrate_main() == 1
    error_line = capsys.readouterr().err
    assert error_line == "ERROR: TenantAIPolicyInvalidError: tenant_ai_policy_invalid:tenant_a:not_an_object\n"


@pytest.mark.parametrize("policy", [
    {"thinking_budget_tokens": "2048"}, {"model_id": "  "}, {"reasoning_effort": "max"},
    {"model_id": 5, "secret_note": 1}, [], False, 0, "", ["model_id"],
])
def test_prompt_lab_refuses_what_production_refuses(tmp_path, policy):
    with pytest.raises(LabError, match="^tenant_policy_invalid$") as caught:
        fixture_runtime(tmp_path, policy)
    assert caught.value.__cause__ is None and caught.value.__context__ is None


def test_prompt_lab_keeps_the_validated_policy(tmp_path):
    runtime = fixture_runtime(tmp_path, {"model_id": "gemini/gemini-3.7-flash", "thinking_budget_tokens": None})
    assert runtime["tenant_policy"] == {"model_id": "gemini/gemini-3.7-flash"}
    assert runtime["agents"]["assistant"]["model"] == "gemini/gemini-3.7-flash"


def test_a_worker_job_keeps_the_policy_code(client, admin_headers, planted, monkeypatch):
    from dataclasses import replace

    from app.services import jobs
    from test_job_error_details import _job

    planted('{"thinking_budget_tokens": "bad", "secret_note": 1}')
    job_id = _job("memory_reindex")
    # The real worker loop and the real provider resolution; only the handler body is replaced.
    monkeypatch.setitem(jobs.JOB_TYPES, "memory_reindex", replace(
        jobs.JOB_TYPES["memory_reindex"], run=lambda job: jobs.get_evaluator_provider(tenant_id=job.tenant_id)))
    assert jobs.process_jobs_once()
    payload = client.get(f"/v1/jobs/{job_id}", headers=admin_headers).json()
    # Not permanent: tenant_ai_policy_invalid is not in jobs.PERMANENT_ERROR_CODES, so the job retries to max_attempts.
    assert (payload["error_code"], payload["status"]) == ("tenant_ai_policy_invalid", "retrying")
    assert payload["last_error_detail"] == "tenant_ai_policy_invalid; error_class=TenantAIPolicyInvalidError"
