"""The assistant's dedicated thread limiter uses the API process setting."""

import os
from pathlib import Path
import subprocess
import sys

import pytest
from pydantic import ValidationError

from app.core.config import Settings


@pytest.mark.parametrize("override, expected", [(None, 64), ("3", 3)])
def test_assistant_turn_limiter_uses_process_setting(override, expected):
    api_dir = Path(__file__).resolve().parents[1]
    env = {
        **os.environ,
        "PYTHONPATH": str(api_dir),
        "AIW_DATABASE_URL": "postgresql+psycopg://test:test@127.0.0.1/test",
    }
    env.pop("AIW_ASSISTANT_TURN_THREAD_LIMIT", None)
    if override is not None:
        env["AIW_ASSISTANT_TURN_THREAD_LIMIT"] = override
    result = subprocess.run(
        [sys.executable, "-c",
         "from app.api.v1.endpoints.candidate_workspace import _ASSISTANT_TURN_LIMITER; "
         "print(_ASSISTANT_TURN_LIMITER.total_tokens)"],
        env=env, capture_output=True, text=True, check=True, timeout=20,
    )
    assert result.stdout.strip() == str(expected)


def test_assistant_turn_thread_limit_rejects_zero(monkeypatch):
    monkeypatch.setenv("AIW_ASSISTANT_TURN_THREAD_LIMIT", "0")
    with pytest.raises(ValidationError, match="assistant_turn_thread_limit"):
        Settings(database_url="postgresql+psycopg://test:test@127.0.0.1/test")
