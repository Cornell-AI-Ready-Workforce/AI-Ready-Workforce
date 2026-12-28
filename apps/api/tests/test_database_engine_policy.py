from app.core.config import Settings
from app.db.session import database_engine_kwargs


def test_postgres_engine_policy_bounds_pool_and_server_work() -> None:
    settings = Settings(
        database_pool_size=7,
        database_max_overflow=3,
        database_pool_timeout_seconds=9,
        database_pool_recycle_seconds=1200,
        database_statement_timeout_ms=45_000,
        database_lock_timeout_ms=4_000,
        database_idle_transaction_timeout_ms=30_000,
        database_application_name="aiw-test",
    )

    kwargs = database_engine_kwargs(
        "postgresql+psycopg://runtime:secret@db.example/aiw",
        settings=settings,
    )

    assert kwargs["pool_size"] == 7
    assert kwargs["max_overflow"] == 3
    assert kwargs["pool_timeout"] == 9
    assert kwargs["pool_recycle"] == 1200
    options = kwargs["connect_args"]["options"]
    assert "statement_timeout=45000" in options
    assert "lock_timeout=4000" in options
    assert "idle_in_transaction_session_timeout=30000" in options
    assert kwargs["connect_args"]["application_name"] == "aiw-test"
    # A lost network must fail in seconds, but not before a slow statement can finish.
    assert kwargs["connect_args"]["connect_timeout"] == 5
    assert kwargs["connect_args"]["tcp_user_timeout"] == 50_000
    assert kwargs["connect_args"]["keepalives_idle"] == 30


def test_sqlite_engine_policy_does_not_apply_postgres_pool_or_timeouts() -> None:
    kwargs = database_engine_kwargs(
        "sqlite+pysqlite:///:memory:",
        settings=Settings(),
    )

    assert kwargs["connect_args"] == {"check_same_thread": False}
    assert "pool_size" not in kwargs
    assert "pool_timeout" not in kwargs
