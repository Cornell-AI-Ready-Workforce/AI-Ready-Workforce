from __future__ import annotations

import re
import json
import tomllib
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
RUNTIME_DOCKERFILE = ROOT / "deploy/session-runtime/Dockerfile"
RUNTIME_PROFILE = ROOT / "deploy/session-runtime/profiles/candidate-python-data-v1.json"
PYPROJECT = ROOT / "pyproject.toml"
MAKEFILE = ROOT / "Makefile"

REQUIRED_CANDIDATE_PYTHON_PACKAGES = {
    "duckdb",
    "matplotlib",
    "numpy",
    "openpyxl",
    "pandas",
    "scikit-learn",
    "seaborn",
}


def _dependency_name(requirement: str) -> str:
    return re.split(r"[\[<>=!~; ]", requirement, maxsplit=1)[0].strip().lower()


def test_session_runtime_image_installs_locked_candidate_python_stack():
    dockerfile = RUNTIME_DOCKERFILE.read_text(encoding="utf-8")

    assert "FROM python:3.14.11-slim-trixie" in dockerfile
    assert "COPY pyproject.toml uv.lock ./" in dockerfile
    assert re.search(
        r"^COPY --from=ghcr\.io/astral-sh/uv:0\.14\.0@sha256:[0-9a-f]{64} /uv /uvx /bin/$",
        dockerfile, re.MULTILINE,
    )
    assert "pip install" not in dockerfile
    assert "--mount=type=cache,target=/root/.cache/uv" in dockerfile
    assert "COPY packages/aiw-scoring/pyproject.toml ./packages/aiw-scoring/" in dockerfile
    assert "uv sync --locked --no-dev --no-install-workspace" in dockerfile
    assert 'ENV PATH="/runtime/.venv/bin:${PATH}"' in dockerfile
    assert "USER 65534:65534" in dockerfile


def test_candidate_python_packages_are_declared_in_the_locked_runtime_manifest():
    pyproject = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    declared = {
        _dependency_name(requirement)
        for requirement in pyproject["project"]["dependencies"]
    }

    assert REQUIRED_CANDIDATE_PYTHON_PACKAGES <= declared


def test_candidate_runtime_profile_matches_locked_candidate_python_stack():
    profile = json.loads(RUNTIME_PROFILE.read_text(encoding="utf-8"))
    profile_packages = set(profile["python_packages"])

    assert profile["profile_id"] == "candidate-python-data-v1"
    assert profile["network_egress"] == "deny_by_default"
    assert REQUIRED_CANDIDATE_PYTHON_PACKAGES <= profile_packages
    assert {"pandas", "numpy", "duckdb", "sklearn"} <= set(profile["smoke_imports"])


def test_session_runtime_smoke_gate_builds_and_probes_the_runtime_image():
    makefile = MAKEFILE.read_text(encoding="utf-8")

    assert "docker build -f deploy/session-runtime/Dockerfile" in makefile
    assert "uv run python apps/api/scripts/check_session_runtime.py" in makefile
    assert "runtime-profile-smoke" in makefile
    assert "--profile $${AIW_SESSION_EXECUTOR_RUNTIME_PROFILE:-candidate-python-data-v1}" in makefile
