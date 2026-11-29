"""The operator API key downgrade never drops a hash input that existing audit rows need."""
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from app.core.platform_operator_audit_hash import compute_platform_operator_audit_hash
from app.db.platform_operator_audit import verify_platform_operator_audit_chain

PREDECESSOR = "20261020_0001_submit_source"
TARGET = "20261102_0002_operator_api_keys"
REFUSAL = "Refusing to downgrade: platform_operator_audit_logs has rows with api_key_id"
COLUMNS = "id, actor_subject, action, outcome, target_tenant_id, request_id, created_at, prev_hash, entry_hash"


@pytest.fixture()
def migrated():
    """A scratch database at the key migration: (alembic config, engine, database name)."""
    from app.db.session import engine

    database = "operator_keys_migration_" + uuid4().hex[:12]
    owner = create_engine(engine.url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    api_dir = Path(__file__).resolve().parents[1]
    cfg = Config(str(api_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(api_dir / "alembic"))
    url = engine.url.set(database=database)
    cfg.attributes["database_url_override"] = url.render_as_string(hide_password=False)
    db_engine = create_engine(url)
    try:
        with owner.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{database}"'))
        command.upgrade(cfg, TARGET)
        yield cfg, db_engine, database
    finally:
        db_engine.dispose()
        with owner.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        owner.dispose()


def _append_chain(conn, api_key_ids):
    prev_hash, start = "GENESIS", datetime.now(timezone.utc)
    for offset, api_key_id in enumerate(api_key_ids):
        row = {"id": str(uuid4()), "actor_subject": "operator@cornell.edu", "action": "operator_api_key_use",
               "outcome": "success", "target_tenant_id": None, "request_id": str(uuid4()),
               "created_at": start + timedelta(seconds=offset)}
        entry_hash = compute_platform_operator_audit_hash(
            prev_hash=prev_hash, entry_id=row["id"], api_key_id=api_key_id,
            **{key: row[key] for key in ("actor_subject", "action", "outcome", "target_tenant_id", "request_id", "created_at")},
        )
        conn.execute(text(f"INSERT INTO platform_operator_audit_logs ({COLUMNS}, api_key_id) VALUES "
                          "(:id, :actor_subject, :action, :outcome, :target_tenant_id, :request_id, :created_at, "
                          ":prev_hash, :entry_hash, :api_key_id)"),
                     {**row, "prev_hash": prev_hash, "entry_hash": entry_hash, "api_key_id": api_key_id})
        prev_hash = entry_hash


def _verify(engine):
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT * FROM platform_operator_audit_logs ORDER BY created_at, id")).mappings().all()
    return verify_platform_operator_audit_chain([dict(row) for row in rows])


def _assert_schema(engine, *, keyed):
    schema = inspect(engine)
    columns = {column["name"] for column in schema.get_columns("platform_operator_audit_logs")}
    assert ("api_key_id" in columns) is keyed
    assert schema.has_table("operator_api_keys") is keyed
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT version_num FROM alembic_version")) == (TARGET if keyed else PREDECESSOR)


@pytest.mark.parametrize("keyed", [True, False], ids=["keyed rows", "legacy rows only"])
def test_downgrade_keeps_the_operator_audit_chain_verifiable(migrated, keyed):
    cfg, engine, _ = migrated
    with engine.begin() as conn:
        _append_chain(conn, [None, str(uuid4()) if keyed else None, None])
    assert _verify(engine).valid

    if keyed:
        with pytest.raises(RuntimeError, match=REFUSAL):
            command.downgrade(cfg, PREDECESSOR)
    else:
        command.downgrade(cfg, PREDECESSOR)

    _assert_schema(engine, keyed=keyed)
    result = _verify(engine)
    assert (result.valid, result.checked_entries) == (True, 3)


def test_downgrade_waits_for_an_in_flight_keyed_audit_row_and_refuses(migrated):
    cfg, engine, database = migrated
    outcome: list[BaseException | None] = []

    def downgrade():
        try:
            command.downgrade(cfg, PREDECESSOR)
            outcome.append(None)
        except BaseException as exc:  # the main thread asserts on it
            outcome.append(exc)

    writer = engine.connect()
    runner = threading.Thread(target=downgrade, daemon=True)
    try:
        writer.begin()
        _append_chain(writer, [str(uuid4())])  # inserted, not committed
        runner.start()
        # Autocommit: PostgreSQL keeps one pg_stat_activity snapshot for a whole transaction.
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as probe:
            deadline = time.monotonic() + 30
            while not probe.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = :db "
                                        "AND wait_event_type = 'Lock'"), {"db": database}):
                assert time.monotonic() < deadline, "the downgrade never waited on the audit table"
                time.sleep(0.05)
        writer.commit()
        runner.join(timeout=30)
    finally:
        writer.close()
    assert not runner.is_alive()

    assert len(outcome) == 1 and isinstance(outcome[0], RuntimeError) and REFUSAL in str(outcome[0])
    _assert_schema(engine, keyed=True)
    result = _verify(engine)
    assert (result.valid, result.checked_entries) == (True, 1)
