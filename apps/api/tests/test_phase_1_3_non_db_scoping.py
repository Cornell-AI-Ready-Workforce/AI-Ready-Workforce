"""Phase 1.3 non-DB tenant scoping primitives.

Locks behavior of:
* :class:`TenantStoragePath` — refuses unscoped object-storage paths.
* :class:`LLMCallContext` — round-trips through ``as_log_dict``.
* ``LiteLLMProvider._invoke`` emits a structured log line containing tenant
  metadata when a context is supplied.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

import pytest

from app.core.tenant_storage import TenantStoragePath
from app.providers.llm_call_context import EXCLUDED_SIM_LLM_CALL_CONTEXT, LLMCallContext
from app.services.org_directory import ensure_organization
from app.services import tenant_storage


class TestTenantStoragePath:
    def test_join_builds_tenant_prefixed_path(self) -> None:
        path = TenantStoragePath("tenant_alpha")
        assert (
            path.join("reports", "session_42", "summary.pdf")
            == "s3://aiw-operational/tenant_alpha/reports/session_42/summary.pdf"
        )

    def test_prefix_returns_tenant_root(self) -> None:
        assert (
            TenantStoragePath("tenant_alpha").prefix()
            == "s3://aiw-operational/tenant_alpha/"
        )

    def test_custom_bucket(self) -> None:
        path = TenantStoragePath("tenant_alpha", bucket="aiw-eu")
        assert path.join("x").startswith("s3://aiw-eu/tenant_alpha/")

    def test_empty_tenant_id_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="tenant_id"):
            TenantStoragePath("")

    def test_slash_in_tenant_id_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="invalid characters"):
            TenantStoragePath("foo/bar")

    def test_slash_in_path_part_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="invalid characters"):
            TenantStoragePath("tenant_a").join("dir/sub")

    def test_dot_segment_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="reserved|invalid characters"):
            TenantStoragePath("tenant_a").join("..")

    def test_empty_path_part_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="empty"):
            TenantStoragePath("tenant_a").join("")

    def test_at_least_one_part_required(self) -> None:
        with pytest.raises(ValueError, match="at least one"):
            TenantStoragePath("tenant_a").join()

    def test_write_target_includes_registered_kms_key(self, client) -> None:
        from app.repositories.store import store

        store.tenant_databases["tenant_alpha"] = {
            "tenant_id": "tenant_alpha",
            "connection_url": "sqlite+pysqlite:///:memory:",
            "kms_key_id": "kms-key-alpha",
            "provisioned_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        }

        target = TenantStoragePath("tenant_alpha").write_target("reports", "r1.pdf", kms_key_id_for=tenant_storage.tenant_kms_key_id)
        assert target.uri == "s3://aiw-operational/tenant_alpha/reports/r1.pdf"
        assert target.kms_key_id == "kms-key-alpha"

    def test_write_target_without_registry_has_no_kms_key(self) -> None:
        target = TenantStoragePath("tenant_without_kms").write_target("reports", "r1.pdf", kms_key_id_for=tenant_storage.tenant_kms_key_id)
        assert target.kms_key_id is None


class TestLLMCallContext:
    def test_log_dict_round_trips(self) -> None:
        ctx = LLMCallContext(
            tenant_id="tenant_alpha",
            purpose="score_dimension",
            session_id="sess_1",
            job_id="job_1",
            case_id="case_1",
            case_version="v3",
            rubric_version="0.2.0",
            scorer_version="0.2.0",
        )
        as_dict = ctx.as_log_dict()
        assert as_dict["tenant_id"] == "tenant_alpha"
        assert as_dict["purpose"] == "score_dimension"
        assert as_dict["job_id"] == "job_1"
        assert as_dict["case_version"] == "v3"
        assert as_dict["prompt_pack_version"] is None

    def test_optional_fields_default_to_none(self) -> None:
        ctx = LLMCallContext(tenant_id="tenant_a", purpose="generate_variant")
        assert ctx.session_id is None
        assert ctx.job_id is None
        assert ctx.rubric_version is None


def _capture_log(caplog: pytest.LogCaptureFixture, fn) -> list[dict]:
    caplog.set_level(logging.INFO, logger="aiw.llm")
    fn()
    return [
        json.loads(record.getMessage())
        for record in caplog.records
        if record.name == "aiw.llm"
    ]


def test_litellm_provider_emits_log_lines_with_tenant_context(
    client,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Phase 1.3 LLM call: every invocation logs tenant metadata.

    Relies on the autouse ``litellm_mocks`` fixture in conftest.py to pin a
    deterministic model catalog and a fake completion function.
    """
    from app.providers.litellm_provider import LiteLLMProvider

    ensure_organization("tenant_alpha")
    provider = LiteLLMProvider(agent_type="evaluator")
    context = LLMCallContext(
        tenant_id="tenant_alpha",
        purpose="steps_cards",
        session_id="sess_1",
        rubric_version="0.2.0",
    )

    schema = {"type": "object", "properties": {}, "additionalProperties": False}
    entries = _capture_log(caplog, lambda: provider.evaluate_structured("hello", response_schema=schema, context=context))
    events = [e["event"] for e in entries]
    assert "llm_call_started" in events
    assert "llm_call_completed" in events
    assert all(e["tenant_id"] == "tenant_alpha" for e in entries)
    assert all(e["purpose"] == "steps_cards" for e in entries)
    assert all(e["session_id"] == "sess_1" for e in entries)


def test_litellm_provider_logs_explicit_sim_exclusion(caplog: pytest.LogCaptureFixture) -> None:
    from app.providers.litellm_provider import LiteLLMProvider

    provider = LiteLLMProvider(agent_type="evaluator")
    entries = _capture_log(
        caplog,
        lambda: provider.annotate_segments(
            "hello", context=EXCLUDED_SIM_LLM_CALL_CONTEXT
        ),
    )
    events = [e["event"] for e in entries]
    assert "llm_call_started" in events
    assert "llm_call_completed" in events
    for e in entries:
        assert "tenant_id" not in e
        assert e["accounting_scope"] == "excluded_sim"
        assert e["reason"] == "sim_harness"
