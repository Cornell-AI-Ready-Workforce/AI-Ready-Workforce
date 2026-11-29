"""Pin independent global and workspace-turn request timeouts (L607)."""

from __future__ import annotations

from app.core.config import Settings


def test_provider_request_timeout_default_accommodates_tool_history_turns(
    monkeypatch,
) -> None:
    monkeypatch.delenv("AIW_PROVIDER_REQUEST_TIMEOUT_SECONDS", raising=False)
    monkeypatch.setenv("AIW_DATABASE_URL", "postgresql+psycopg://x:x@localhost:5/x")
    assert Settings().provider_request_timeout_seconds == 240.0


def test_workspace_turn_timeout_default_and_stale_window(monkeypatch) -> None:
    from app.services.candidate_workspace_turn import lifecycle

    monkeypatch.delenv("AIW_ASSISTANT_TURN_REQUEST_TIMEOUT_SECONDS", raising=False)
    settings = Settings()
    assert settings.assistant_turn_request_timeout_seconds == 480.0
    monkeypatch.setattr(lifecycle, "get_settings", lambda: settings)
    assert lifecycle._assistant_turn_stale_after().total_seconds() == 515.0
    settings.provider_request_timeout_seconds = 600.0
    assert lifecycle._assistant_turn_stale_after().total_seconds() == 515.0
