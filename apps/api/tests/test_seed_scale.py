"""The destructive seed boundary must reject existing or non-scale databases."""
import pytest
from sqlalchemy import create_engine, text

from scripts.seed_scale import seed


@pytest.mark.parametrize("url", [
    "sqlite:///aiw_scale_test", "postgresql+psycopg://invalid/production",
    "postgresql+psycopg://db.example:56433/aiw_scale_test",
    "postgresql+psycopg://localhost:5432/aiw_scale_test",
    "postgresql+psycopg://127.0.0.1:5433/aiw_scale_test",
    "postgresql+psycopg://[::1]:55433/aiw_scale_test",
    "postgresql+psycopg://localhost/aiw_scale_test",
    "postgresql+psycopg://localhost:56433/aiw_scale_test?host=db.example",
])
def test_scale_seed_rejects_non_disposable_targets_before_connecting(url, tmp_path):
    with pytest.raises(ValueError, match="disposable"):
        seed(url, sessions=2000, tenants=2, random_seed=406, participants=2, output=tmp_path)


def test_scale_seed_refuses_populated_database_without_mutation(tmp_path, monkeypatch):
    from app.db.session import engine
    from scripts import seed_scale
    # The normal suite already migrated this owner-role DB. Return that real
    # connection only after the scale name check; no scale-only production seam.
    real_engine = create_engine(engine.url)
    monkeypatch.setattr("sqlalchemy.create_engine", lambda _url: real_engine)
    with real_engine.connect() as conn:
        before = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
    with pytest.raises(ValueError, match="empty database"):
        seed_scale.seed("postgresql+psycopg://127.0.0.1:56433/aiw_scale_existing", sessions=2000,
                        tenants=2, random_seed=406, participants=2, output=tmp_path)
    with real_engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == before
    real_engine.dispose()


def test_seed_credentials_are_private_before_content_is_written(tmp_path, monkeypatch):
    from pathlib import Path
    from scripts.seed_scale import write_private
    original = Path.write_text
    modes = []

    def observed_write(path, content, **kwargs):
        modes.append(path.stat().st_mode & 0o777)
        return original(path, content, **kwargs)

    monkeypatch.setattr(Path, "write_text", observed_write)
    for name in ("runtime-password", "participants.json"):
        path = tmp_path / name
        write_private(path, "secret")
        assert path.read_text() == "secret"
        with pytest.raises(FileExistsError):
            write_private(path, "replacement")
    assert modes == [0o600, 0o600]


@pytest.mark.parametrize("key", ["PGHOSTADDR", "PGSERVICE", "PGSERVICEFILE"])
def test_seed_refuses_libpq_overrides_before_engine_creation(tmp_path, monkeypatch, key):
    monkeypatch.setenv(key, "remote")
    monkeypatch.setattr("sqlalchemy.create_engine", lambda url: pytest.fail("created engine"))
    with pytest.raises(ValueError, match=key):
        seed("postgresql+psycopg://127.0.0.1:56433/aiw_scale_gate", sessions=2000,
             tenants=2, random_seed=406, participants=2, output=tmp_path)
