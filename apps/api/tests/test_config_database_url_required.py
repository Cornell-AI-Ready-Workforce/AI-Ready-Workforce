from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_settings_requires_database_url(monkeypatch):
    """A missing AIW_DATABASE_URL must fail loudly at Settings construction,
    never silently fall back to an on-disk SQLite file."""
    monkeypatch.delenv("AIW_DATABASE_URL", raising=False)

    with pytest.raises(ValidationError) as excinfo:
        Settings()

    assert "AIW_DATABASE_URL" in str(excinfo.value)


def test_settings_rejects_blank_database_url(monkeypatch):
    monkeypatch.setenv("AIW_DATABASE_URL", "   ")

    with pytest.raises(ValidationError) as excinfo:
        Settings()

    assert "AIW_DATABASE_URL" in str(excinfo.value)


def test_settings_accepts_explicit_database_url(monkeypatch):
    monkeypatch.setenv(
        "AIW_DATABASE_URL", "postgresql+psycopg://aiw_app:pw@localhost:5432/aiw"
    )

    settings = Settings()

    assert settings.database_url == "postgresql+psycopg://aiw_app:pw@localhost:5432/aiw"
