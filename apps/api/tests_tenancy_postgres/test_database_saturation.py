"""Issue #399: real PostgreSQL cancellation, pool recovery, and independent readiness."""

import os
import subprocess
import sys
import textwrap

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

PREAMBLE = """
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.main import app
from app.api.v1.endpoints import candidate_workspace, sessions, assessment_runs
from app.core.config import get_settings
from app.core.security import issue_access_token
from app.db.session import engine, SessionLocal
from app.services.org_directory import ensure_organization

client = TestClient(app, raise_server_exceptions=False)
ensure_organization('saturation-test', slug='saturation-test')
token = issue_access_token(role='candidate', user_id='cand',
                          tenant_id='saturation-test', org_slug='saturation-test')
headers = {'Authorization': f'Bearer {token.access_token}'}
sid = str(uuid4())
path = f'/v1/sessions/{sid}/workspace/progress'
records = []
class Capture(logging.Handler):
    def emit(self, record):
        records.append(json.loads(record.getMessage()))
logging.getLogger('aiw.request').addHandler(Capture())
"""


def _run(runtime_role_url, script, *, pool_timeout="0.2"):
    env = {
        **os.environ,
        "AIW_DATABASE_URL": runtime_role_url,
        "AIW_DATABASE_POOL_SIZE": "2",
        "AIW_DATABASE_MAX_OVERFLOW": "0",
        "AIW_DATABASE_POOL_TIMEOUT_SECONDS": pool_timeout,
        "AIW_DATABASE_STATEMENT_TIMEOUT_MS": "30000",
        "AIW_MODEL_PROVIDER": "smoke",
        "AIW_JWT_SIGNING_KEYS": '{"v1":"tenancy-test-signing-key-00000000"}',
        "PYTHONPATH": "apps/api",
    }
    result = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(PREAMBLE) + textwrap.dedent(script)],
        env=env, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_slow_poll_cancels_and_other_database_route_stays_responsive(runtime_role_url):
    _run(runtime_role_url, """
        from tests_tenancy_postgres.test_event_stream_append_only import _seed_session
        normal_sid = _seed_session(engine, 'saturation-test')
        entered = Event()
        def slow_read(*args, **kwargs):
            with SessionLocal() as db:
                # Checkout before releasing the concurrent reader.
                db.execute(text('SELECT 1'))
                entered.set()
                db.execute(text('SELECT pg_sleep(10)'))
            raise HTTPException(404, 'synthetic_missing_session')
        candidate_workspace.get_session_for_access = slow_read

        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=1) as executor:
            slow = executor.submit(client.get, path, headers=headers)
            assert entered.wait(3)
            durations = []
            for _ in range(10):
                other_started = time.monotonic()
                # This real route reads session and event rows through the same pool.
                response = client.get(f'/v1/sessions/{normal_sid}/events', headers=headers)
                durations.append(time.monotonic() - other_started)
                assert response.status_code == 200, response.text
                assert response.json()['items'] == []
            response = slow.result()
        elapsed = time.monotonic() - started
        assert response.status_code == 503, response.text
        assert response.json()['error_code'] == 'database_statement_timeout'
        assert response.json()['retryable'] is True
        assert response.headers['Retry-After'] == '1'
        assert 4.5 <= elapsed < 7, elapsed
        assert max(durations) < 2, durations
        failures = [r for r in records if r['event'] == 'database_query_canceled']
        assert len(failures) == 1, records
        assert failures[0]['exception'] == 'QueryCanceled'
        with SessionLocal() as db:
            assert db.scalar(text('SELECT 1')) == 1
    """)


def test_each_poll_transaction_has_short_timeout_without_changing_other_routes(runtime_role_url):
    _run(runtime_role_url, """
        observed = []
        def probe(*args, **kwargs):
            with SessionLocal() as db:
                observed.append(db.scalar(text('SHOW statement_timeout')))
                db.commit()
                observed.append(db.scalar(text('SHOW statement_timeout')))
            raise HTTPException(404, 'synthetic_missing_session')
        candidate_workspace.get_session_for_access = probe
        sessions.get_session_access_for_user = probe
        assessment_runs.get_session_access = probe
        paths = [f'/v1/sessions/{sid}/workspace/{suffix}'
                 for suffix in ('progress', 'conversation', 'artifacts')]
        paths += [f'/v1/sessions/{sid}/scoring-job',
                  f'/v1/assessment-sessions/{sid}/debrief',
                  f'/v1/assessment-sessions/{sid}/self-assessment']
        for poll in paths:
            assert client.get(poll, headers=headers).status_code == 404
        assert observed == ['5s'] * 12, observed
        observed.clear()
        assert client.get(f'/v1/sessions/{sid}/workspace/runtime-profile',
                          headers=headers).status_code == 404
        assert observed == ['30s', '30s'], observed
    """)


def test_exhausted_pool_returns_retryable_503_and_recovers(runtime_role_url):
    _run(runtime_role_url, """
        from tests_tenancy_postgres.staff_identity import provisioned_access_token
        staff = provisioned_access_token(role='admin', user_id='pool-staff',
                                         tenant_id='saturation-test', org_slug='saturation-test')
        with engine.connect(), engine.connect():
            for request_headers in (headers, {'Authorization': f'Bearer {staff.access_token}'}):
                records.clear()
                response = client.get(f'/v1/sessions/{sid}', headers=request_headers)
                assert response.status_code == 503, response.text
                assert response.headers['Retry-After'] == '1'
                assert response.json()['error_code'] == 'database_pool_timeout'
                assert response.json()['retryable'] is True
                failures = [r for r in records if r['event'] == 'database_pool_timeout']
                assert len(failures) == 1, records
        assert client.get(f'/v1/sessions/{sid}', headers=headers).status_code == 404
    """)


def test_readiness_ignores_request_pool_exhaustion_but_detects_unreachable_database(runtime_role_url):
    _run(runtime_role_url, """
        with engine.connect(), engine.connect():
            started = time.monotonic()
            response = client.get('/v1/meta/ready')
            assert response.status_code == 200, response.text
            assert time.monotonic() - started < 2

        # A closed local port proves an unreachable database reports not-ready.
        import socket
        from sqlalchemy import create_engine
        from app.api.v1.endpoints import meta
        with socket.socket() as closed_port:
            closed_port.bind(('127.0.0.1', 0))
            port = closed_port.getsockname()[1]
            meta._READINESS_ENGINE.dispose()
            meta._READINESS_ENGINE = create_engine(engine.url.set(host='127.0.0.1', port=port),
                                                   connect_args={'connect_timeout': 2})
            try:
                response = client.get('/v1/meta/ready')
            finally:
                meta._READINESS_ENGINE.dispose()
        assert response.status_code == 503, response.text
        assert 'database' in response.json()['detail']
    """)


def test_readiness_bypasses_saturated_request_threadpool(runtime_role_url):
    _run(runtime_role_url, """
        import anyio

        async def borrowed_threads():
            return anyio.to_thread.current_default_thread_limiter().borrowed_tokens

        with TestClient(app, raise_server_exceptions=False) as client:
            with ThreadPoolExecutor(max_workers=61) as executor:
                with engine.connect(), engine.connect():
                    polls = [executor.submit(client.get, path, headers=headers) for _ in range(60)]
                    deadline = time.monotonic() + 5
                    while client.portal.call(borrowed_threads) < 40:
                        assert time.monotonic() < deadline, 'request threadpool did not saturate'
                        time.sleep(0.01)
                    started = time.monotonic()
                    ready = executor.submit(client.get, '/v1/meta/ready')
                    response = ready.result(timeout=2)
                    assert response.status_code == 200, response.text
                    assert time.monotonic() - started < 2
                    assert all(not poll.done() for poll in polls)
                for poll in polls:
                    assert poll.result().status_code in (404, 503)
    """, pool_timeout="10")


def test_readiness_reconnects_after_its_backend_is_terminated(runtime_role_url):
    _run(runtime_role_url, """
        response = client.get('/v1/meta/ready')
        assert response.status_code == 200, response.text
        with engine.connect() as db:
            pid = db.execute(text(
                "SELECT pid FROM pg_stat_activity WHERE datname = current_database() "
                "AND application_name = 'aiw-readiness'"
            )).scalar_one()
            assert db.scalar(text('SELECT pg_terminate_backend(:pid, 1000)'), {'pid': pid}) is True

        started = time.monotonic()
        response = client.get('/v1/meta/ready')
        assert response.status_code == 200, response.text
        assert time.monotonic() - started < 5
        with engine.connect() as db:
            replacement_pid = db.execute(text(
                "SELECT pid FROM pg_stat_activity WHERE datname = current_database() "
                "AND application_name = 'aiw-readiness'"
            )).scalar_one()
        assert replacement_pid != pid
    """)


def test_pending_age_measures_supported_job_eligibility_and_respects_rls(runtime_role_url):
    _run(runtime_role_url, """
        from datetime import datetime, timedelta, timezone
        from app.core.principal_context import with_principal
        from app.db.router import get_session_for_tenant
        from app.models.jobs import JobRunModel
        from app.services import jobs
        from app.services.job_dispatch import worker_principal_for_tenant

        now = datetime.now(timezone.utc)
        jobs._now = lambda: now
        def seed(tenant, job_type, status, created_seconds, next_seconds):
            ensure_organization(tenant)
            with with_principal(worker_principal_for_tenant(tenant)):
                with get_session_for_tenant(tenant) as db:
                    db.add(JobRunModel(
                        id=str(uuid4()), tenant_id=tenant, created_by='worker',
                        job_type=job_type, target_type='session', target_id=str(uuid4()),
                        status=status, request_payload={}, attempt_count=1, max_attempts=3,
                        created_at=now - timedelta(seconds=created_seconds), updated_at=now,
                        next_attempt_at=(now - timedelta(seconds=next_seconds)) if next_seconds is not None else None,
                    ))
                    db.commit()

        seed('age-a', 'score', 'retrying', 500, 20)
        seed('age-a', 'unsupported', 'pending', 900, None)
        seed('age-b', 'score', 'pending', 700, None)
        with with_principal(worker_principal_for_tenant('age-a')):
            assert jobs.get_queue_runtime_metrics('age-a')['queue_oldest_pending_age_seconds'] == 20
        with with_principal(worker_principal_for_tenant('age-b')):
            assert jobs.get_queue_runtime_metrics('age-b')['queue_oldest_pending_age_seconds'] == 700
        ensure_organization('age-empty')
        with with_principal(worker_principal_for_tenant('age-empty')):
            # The older pending jobs in both other tenants must remain invisible.
            assert jobs.get_queue_runtime_metrics('age-empty')['queue_oldest_pending_age_seconds'] == 0
        seed('age-c', 'score', 'retrying', 500, -120)
        with with_principal(worker_principal_for_tenant('age-c')):
            assert jobs.get_queue_runtime_metrics('age-c')['queue_oldest_pending_age_seconds'] == 0
    """)
