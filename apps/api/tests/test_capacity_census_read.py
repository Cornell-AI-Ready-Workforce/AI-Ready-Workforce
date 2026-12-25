"""Check the production census runner against synthetic cross-tenant data."""

from datetime import datetime, timezone
import re
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from app.db.session import engine
from latency_census_fixtures import SECRET, LatencySeed
from scripts.apply_schema_one_shot import apply_schema_one_shot
from test_ws23_employee_links import employee_assignment as employee_assignment, upload_employees
from test_ws23_scenarios import scenario_library as scenario_library


@pytest.fixture
def census_url():
    role = "capacity_" + uuid4().hex
    with engine.begin() as conn:
        conn.exec_driver_sql(f"CREATE ROLE {role} NOLOGIN NOSUPERUSER NOBYPASSRLS")
        conn.exec_driver_sql(f"GRANT USAGE ON SCHEMA public TO {role}")
        conn.exec_driver_sql(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {role}")
    url = engine.url.update_query_dict({"options": f"-crole={role}"})
    try:
        yield url
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"DROP OWNED BY {role}")
            conn.exec_driver_sql(f"DROP ROLE {role}")


def test_capacity_census_read(client, operator_headers, employee_assignment, capsys, census_url):
    org, assignment = employee_assignment
    response = upload_employees(client, operator_headers, org, assignment["scenario_id"],
                                b"email\na@acme.example\nb@acme.example\n")
    assert response.status_code == 201
    with engine.begin() as conn:
        seed = LatencySeed(conn)
        seed.now = datetime(2025, 1, 31, 23, 55, tzinfo=timezone.utc)
        for tenant in ("census_a", "census_b"):
            session = seed.session_for(tenant)
            conn.execute(text("UPDATE sessions SET updated_at=created_at + interval '10 minutes' WHERE id=:id"),
                         dict(id=session))
            seed.job(tenant, attempts=2)
            call = seed.call(tenant, session, purpose="steps_judge", params={"http_status": 429})
            conn.execute(text("UPDATE llm_call_records SET model_id_called='model-test' WHERE id=:id"), dict(id=call))
            seed.call(tenant, session, params={"http_status": 200})

    reader = create_engine(census_url)
    try:
        with reader.connect() as conn:
            assert conn.scalar(text("SELECT row_security_active('sessions')"))
            assert conn.scalar(text("SELECT count(*) FROM sessions")) == 0
    finally:
        reader.dispose()
    capsys.readouterr()
    apply_schema_one_shot(database_url=census_url.render_as_string(hide_password=False),
                          filename="capacity-census-read.sql")
    output = capsys.readouterr().out
    assert all(value not in output for value in (SECRET, "census_a", "census_b", "@acme.example", *seed.ids))
    lines = [line.removeprefix("schema-one-shot: NOTICE capacity-census: ") for line in output.splitlines()]
    assert "read_only=on statement_timeout=1min" in lines
    assert any(re.fullmatch(r"database_bytes=[1-9]\d* default_toast_compression=(pglz|lz4)", line) for line in lines)
    sizes = [int(m[1]) for line in lines if (m := re.fullmatch(r"table=\w+ total_bytes=(\d+) toast_bytes=\d+", line))]
    assert len(sizes) == 10 and sizes == sorted(sizes, reverse=True)
    assert any(re.fullmatch(r"month=2025-01 sessions=2 stored_bytes_per_session=[1-9]\d*", line) for line in lines)
    assert "day=2025-01-31 peak_open_sessions=2" in lines
    assert "day=2025-02-01 peak_open_sessions=2" in lines
    assert "score_queue_wait_p95_ms=2000" in lines
    assert "model=model-test error_code=429 failed_calls=2" in lines
    assert "largest_organization_people=2" in lines
