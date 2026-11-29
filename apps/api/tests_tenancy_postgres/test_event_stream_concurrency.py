"""WS10 A1 criterion 2 — concurrent per-session position contiguity (Postgres).

Two appenders writing to the same session at once must produce gap-free, unique
``stream_position`` values. The guarantee is the ``FOR UPDATE`` lock of the
session row in ``SQLEventMap.append_batch``: without it, both transactions read
the same ``MAX(stream_position)`` and collide on the position unique constraint.
"""

from __future__ import annotations

from tests_tenancy_postgres.session_rows import insert_session

import secrets
import threading
from datetime import datetime, timezone

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.events import SCHEMA_VERSION, build_stream_events
from app.events.envelope import EVENT_PAYLOAD_SCHEMA_VERSION
from app.events.registry import upcast_event_payload
from app.repositories.sql_store_domains.events import SQLEventMap


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

_EVENTS_PER_THREAD = 6
_THREADS = 2


def _seed_session(owner_engine: Engine, tenant_id: str, session_id: str) -> None:
    now = datetime.now(timezone.utc)
    case_id = f"case_{secrets.token_hex(4)}"
    task_family_id = f"tf_{secrets.token_hex(4)}"
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO case_specs (
                    id, tenant_id, title, scenario, artifacts, metrics,
                    allowed_tools, simulator_block_ids, simulator_tool_ids,
                    status, version, assessment_format, datasets, parts,
                    blueprint_summary, blueprint_validation, created_at, updated_at
                ) VALUES (
                    :id, :tenant_id, 'Concurrency Seed', 'Seed', '[]'::json, '[]'::json,
                    '[]'::json, '[]'::json, '[]'::json, 'draft', 'v1',
                    'analysis_simulation', '[]'::json, '[]'::json, '{}'::json,
                    '{}'::json, :now, :now
                )
                """
            ),
            {"id": case_id, "tenant_id": tenant_id, "now": now},
        )
        conn.execute(
            text(
                """
                INSERT INTO task_families (
                    id, tenant_id, case_id, variants, rubric_id, status,
                    template_lifecycle_status, version, generation_diagnostics,
                    scoring_config, validity_review, governance_policy
                ) VALUES (
                    :id, :tenant_id, :case_id, '[]'::json, 'rubric_seed', 'published',
                    'active', 1, '{}'::json, '{}'::json, '{}'::json, '{}'::json
                )
                """
            ),
            {"id": task_family_id, "tenant_id": tenant_id, "case_id": case_id},
        )
        insert_session(conn, session_id=session_id, tenant_id=tenant_id,
                       task_family_id=task_family_id, case_id=case_id, now=now)


def test_concurrent_appenders_produce_gap_free_positions(owner_engine: Engine) -> None:
    tenant = f"tenant_conc_{secrets.token_hex(3)}"
    session_id = f"sess_conc_{secrets.token_hex(6)}"
    _seed_session(owner_engine, tenant, session_id)

    factory = sessionmaker(bind=owner_engine, future=True)
    event_map = SQLEventMap(session_factory=factory)

    barrier = threading.Barrier(_THREADS)
    errors: list[BaseException] = []

    def worker(worker_id: int) -> None:
        events = build_stream_events(
            [
                {
                    "event_type": "sql_query_run",
                    "payload": {"worker": worker_id, "i": i},
                    "producer_event_id": f"w{worker_id}-{i}",
                }
                for i in range(_EVENTS_PER_THREAD)
            ],
            producer="execution_runtime",
        )
        barrier.wait()  # start both transactions together to force contention
        try:
            event_map.append_batch(session_id, events)
        except BaseException as exc:  # Surface any thread failure.
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(w,)) for w in range(_THREADS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors, f"appender(s) failed: {errors}"

    stored = event_map.get(session_id)
    positions = sorted(event["stream_position"] for event in stored)
    total = _EVENTS_PER_THREAD * _THREADS
    assert positions == list(range(1, total + 1))  # contiguous, no gaps, no dups
    assert len({event["producer_event_id"] for event in stored}) == total


def test_legacy_payload_version_default_and_new_write_coexist(
    owner_engine: Engine,
) -> None:
    tenant = f"tenant_version_{secrets.token_hex(3)}"
    session_id = f"sess_version_{secrets.token_hex(6)}"
    _seed_session(owner_engine, tenant, session_id)
    now = datetime.now(timezone.utc)
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO event_logs (
                    id, tenant_id, session_id, event_type, payload, created_at,
                    stream_position, occurred_at, schema_version, actor,
                    producer, trust_class, producer_event_id
                ) VALUES (
                    :id, :tenant_id, :session_id, 'notice_acknowledged',
                    '{"source":"legacy"}'::json, :now, 1, :now, '0.3.0',
                    'candidate', 'session_ingest', 'client_observed', 'legacy-1'
                )
                """
            ),
            {
                "id": f"event_{secrets.token_hex(8)}",
                "tenant_id": tenant,
                "session_id": session_id,
                "now": now,
            },
        )

    event_map = SQLEventMap(
        session_factory=sessionmaker(bind=owner_engine, future=True)
    )
    legacy = event_map.get(session_id)[0]
    assert legacy["event_schema_version"] == SCHEMA_VERSION
    assert upcast_event_payload(
        legacy["event_type"],
        legacy["payload"],
        from_version=legacy["event_schema_version"],
    ) == {"source": "legacy"}

    event_map.append_batch(
        session_id,
        build_stream_events(
            [{"event_type": "notice_acknowledged", "payload": {"source": "new"}}],
            producer="session_ingest",
        ),
    )
    stored = event_map.get(session_id)
    assert stored[1]["event_schema_version"] == EVENT_PAYLOAD_SCHEMA_VERSION
