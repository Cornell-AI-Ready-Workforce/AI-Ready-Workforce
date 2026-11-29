import json
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import text


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]
SCRIPT = Path(__file__).resolve().parents[3] / "deploy/aws/one-shots/usage-backfill-zero-reported.sql"


def test_zero_reported_backfill_prices_flash_only_and_restores_rls(owner_engine, runtime_engine):
    script = SCRIPT.read_text()
    body = json.dumps({"usage": {
        "prompt_tokens_details": {"cached_tokens": 200}, "cache_read_input_tokens": 200,
    }})
    cases = [
        ({"priced_model_id": "nto.gemini-3.1-flash-lite"}, "0.000655"),
        ({"priced_model_id": "nto.gemini-3.7-flash"}, "0.00174"),
        ({}, "0.00174"),
        ({"raw_response_body": '{"usage": {}}'}, "0.001875"),
        ({"cost_usd": Decimal("0.0025")}, None),
        ({"cost_source": "unpriced", "cost_usd": None}, None),
        ({"cost_source": "litellm_calculated"}, None),
        ({"priced_model_id": "nto.gemini-4-argon"}, "unpriced"),
        ({"priced_model_id": "nto.google.gemini-3.1-pro-preview"}, "unpriced"),
        ({"priced_model_id": "gemini/gemini-3.8-flash"}, "unpriced"),
        ({"model_id_called": "nto.gemini-3.8-flash", "priced_model_id": "unknown"}, "unpriced"),
        ({"raw_body_purged_at": "2026-10-15T00:00:00Z"}, "unpriced"),
        ({"raw_response_body": "invalid json"}, "unpriced"),
        ({"raw_response_body": '{"usage": {"prompt_tokens_details": {"cached_tokens": 1001}}}'}, "unpriced"),
        ({"raw_response_body": '{"usage": {"prompt_tokens_details": {"cached_tokens": -1}}}'}, "unpriced"),
        ({"raw_response_body": '{"usage": {"prompt_tokens_details": {"cached_tokens": "bad"}}}'}, "unpriced"),
        ({"purpose": "workspace_dictation"}, "unpriced"),
        ({"purpose": "oral_response_transcription"}, "unpriced"),
        ({"request_params": '[{"type": "input_audio"}]'}, "unpriced"),
        ({"request_params": '[{"type": "audio_url"}]'}, "unpriced"),
        ({"prompt_tokens": None}, "unpriced"),
        ({"completion_tokens": None}, "unpriced"),
    ]
    cases = [
        ({**changes, "created_at": created_at}, expected if in_scope else None)
        for created_at, in_scope in (
            ("2026-10-05T23:59:59.999999Z", False),
            ("2026-10-06T00:00:00Z", True),
            ("2026-10-07T00:00:00Z", True),
        )
        for changes, expected in cases
    ]
    rows = []
    with owner_engine.begin() as connection:
        for index, (changes, expected) in enumerate(cases):
            row = dict(id=str(uuid4()), tenant_id=f"backfill-{index % 2}", model_id_called="requested-model",
                priced_model_id="nto.gemini-3.8-flash", cost_source="provider_reported", cost_usd=Decimal("0"),
                prompt_tokens=1000, completion_tokens=300, raw_response_body=body, raw_body_purged_at=None,
                purpose="feedback_assistant_chat", request_params="{}")
            row.update(changes)
            connection.execute(text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"), row)
            connection.execute(text("""
                INSERT INTO llm_call_records (
                    id, tenant_id, agent_type, provider, model_id_called, model_id_served, purpose,
                    request_fingerprint, request_params, raw_response_body, raw_body_purged_at, latency_ms,
                    prompt_tokens, completion_tokens, cost_usd, cost_source, priced_model_id, created_at
                ) VALUES (
                    :id, :tenant_id, 'assistant', 'litellm', :model_id_called, :priced_model_id, :purpose,
                    :id, CAST(:request_params AS json), :raw_response_body, :raw_body_purged_at, 1,
                    :prompt_tokens, :completion_tokens, :cost_usd, :cost_source, :priced_model_id, :created_at
                )
            """), row)
            rows.append((row, expected))

    for priced_count, unpriced_count in ((8, 30), (0, 0)):
        with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            with connection.connection.driver_connection.cursor() as cursor:
                cursor.execute(script)
                statuses = [cursor.statusmessage]
                while cursor.nextset():
                    statuses.append(cursor.statusmessage)
                assert [status for status in statuses if status.startswith("SELECT ")] == [
                    f"SELECT {priced_count}", f"SELECT {unpriced_count}"]
                assert [status for status in statuses if status.startswith("UPDATE ")] == [
                    f"UPDATE {priced_count}", f"UPDATE {unpriced_count}"]
            assert connection.execute(text("""
                SELECT relrowsecurity AND relforcerowsecurity FROM pg_class
                WHERE oid = 'public.llm_call_records'::regclass
            """)).scalar_one() is True

    with owner_engine.begin() as connection:
        for row, expected in rows:
            connection.execute(text("SELECT set_config('app.current_tenant_id', :tenant_id, true)"), row)
            actual = connection.execute(text("""
                SELECT cost_usd, cost_source, priced_model_id, pricing_catalog_version
                FROM llm_call_records WHERE id = :id
            """), row).one()
            if expected == "unpriced":
                assert tuple(actual) == (None, "unpriced", row["priced_model_id"], "litellm-1.105.0")
            elif expected is not None:
                assert tuple(actual) == (
                    Decimal(expected), "litellm_calculated", row["priced_model_id"].replace("nto.", "gemini/"), "litellm-1.105.0")
            else:
                assert tuple(actual) == (row["cost_usd"], row["cost_source"], row["priced_model_id"], None)
    with runtime_engine.begin() as connection:
        connection.execute(text("SELECT set_config('app.current_tenant_id', 'backfill-outsider', true)"))
        assert connection.execute(text("SELECT count(*) FROM llm_call_records WHERE tenant_id LIKE 'backfill-%'")).scalar_one() == 0
