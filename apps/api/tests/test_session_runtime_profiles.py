from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import get_settings
from app.services.session_runtime_profiles import (
    RuntimeProfileError,
    load_runtime_profile,
)


def test_default_runtime_profile_declares_candidate_environment_contract():
    profile = load_runtime_profile("candidate-python-data-v1")

    assert profile.profile_id == "candidate-python-data-v1"
    assert profile.network_egress == "deny_by_default"
    assert profile.resource_limits.cpus == "1"
    assert profile.resource_limits.memory == "512m"
    assert profile.resource_limits.pids == 64
    assert profile.resource_limits.timeout_seconds == 20
    assert {"pandas", "numpy", "duckdb", "scikit-learn"} <= set(profile.python_packages)
    assert {"pandas", "numpy", "duckdb", "sklearn"} <= set(profile.smoke_imports)
    assert {"python", "uv"} <= set(profile.cli_tools)


def test_invalid_runtime_profile_fails_explicitly(tmp_path: Path, monkeypatch):
    profile_dir = tmp_path / "profiles"
    profile_dir.mkdir()
    (profile_dir / "bad.json").write_text(
        json.dumps(
            {
                "profile_id": "bad",
                "display_name": "Bad profile",
                "image": "aiw-session-runtime:latest",
                "network_egress": "deny_by_default",
                "resource_limits": {
                    "cpus": "1",
                    "memory": "512m",
                    "pids": 64,
                    "timeout_seconds": 20,
                    "tmpfs": "/tmp:rw,nosuid,nodev,size=64m",
                },
                "python_packages": ["pandas"],
                "cli_tools": ["python"],
                "smoke_imports": [],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("AIW_SESSION_RUNTIME_PROFILES_DIR", str(profile_dir))
    get_settings.cache_clear()
    try:
        with pytest.raises(RuntimeProfileError, match="runtime_profile_smoke_imports_required"):
            load_runtime_profile("bad")
    finally:
        get_settings.cache_clear()
