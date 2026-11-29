from __future__ import annotations

from pathlib import Path

ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"




def test_alembic_env_passes_disable_existing_loggers_false():
    """env.py must call fileConfig with disable_existing_loggers=False so it does
    not silently disable already-configured aiw.* loggers (breaks caplog in
    co-collected tests)."""
    source = (ALEMBIC_INI.parent / "alembic" / "env.py").read_text(encoding="utf-8")
    assert "disable_existing_loggers=False" in source
