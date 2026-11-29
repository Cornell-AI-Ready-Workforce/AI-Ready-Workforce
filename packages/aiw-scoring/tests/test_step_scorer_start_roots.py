"""Provenance hashes the package source; preflight checks the platform .python-version (L525)."""

import hashlib
import json
import sys
from types import SimpleNamespace

import pytest

from aiw_scoring import step_scorer_start as start

BASE = "https://synthetic.invalid"


class Models:
    """A stub /models reply that lists the synthetic model."""

    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return json.dumps({"data": [{"id": "synthetic"}]}).encode()


@pytest.fixture
def offline(monkeypatch):
    calls = []

    def urlopen(request, *, timeout, context):
        calls.append(request.full_url)
        return Models()

    monkeypatch.setattr(start.urllib.request, "urlopen", urlopen)
    return calls


def running(monkeypatch, version):
    fake = SimpleNamespace(version_info=version, executable=sys.executable, stderr=sys.stderr)
    monkeypatch.setattr(start, "sys", fake)


def test_provenance_hashes_a_non_empty_package_file_set(monkeypatch):
    monkeypatch.setattr(start.subprocess, "check_output", lambda *a, **kw: b"a" * 40)
    assert any((start.REPO / "src/aiw_scoring").rglob("*.py"))
    receipt = start.provenance()
    assert receipt["src_sha256"] != hashlib.sha256().hexdigest()
    assert receipt["python"] == sys.version


def test_preflight_reads_the_platform_root_declaration(offline):
    assert start.PLATFORM_ROOT / "packages" / "aiw-scoring" == start.REPO
    assert (start.PLATFORM_ROOT / ".python-version").is_file()
    assert start.preflight(BASE, "stub", "synthetic") is not None
    assert offline == [f"{BASE}/models"]


@pytest.mark.parametrize(
    ("declared", "version", "refusal"),
    [
        ("3.14", (3, 14, 8), None),
        ("3.14", (3, 14, 0), None),
        ("3.14.8", (3, 14, 8), None),
        ("3.14", (3, 13, 9), "interpreter_version_mismatch"),
        ("3.14.8", (3, 14, 7), "interpreter_version_mismatch"),
        ("3.14t", (3, 14, 8), "interpreter_version_invalid"),
        ("cpython-3.14.8", (3, 14, 8), "interpreter_version_invalid"),
        ("3", (3, 14, 8), "interpreter_version_invalid"),
        ("", (3, 14, 8), "interpreter_version_invalid"),
    ],
)
def test_preflight_compares_at_the_declared_precision(
    tmp_path, monkeypatch, offline, declared, version, refusal
):
    monkeypatch.setattr(start, "PLATFORM_ROOT", tmp_path)
    running(monkeypatch, (*version, "final", 0))
    (tmp_path / ".python-version").write_text(declared + "\n")
    if refusal is None:
        assert start.preflight(BASE, "stub", "synthetic") is not None
        assert offline == [f"{BASE}/models"]
    else:
        with pytest.raises(start.StartRefusal, match=f"^preflight_failed: {refusal}$"):
            start.preflight(BASE, "stub", "synthetic")
        assert offline == []


def test_preflight_refuses_without_the_declaration(tmp_path, monkeypatch, offline):
    monkeypatch.setattr(start, "PLATFORM_ROOT", tmp_path)
    with pytest.raises(start.StartRefusal, match="^preflight_failed: FileNotFoundError$"):
        start.preflight(BASE, "stub", "synthetic")
    assert offline == []
