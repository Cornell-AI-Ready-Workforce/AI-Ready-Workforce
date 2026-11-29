"""Authenticated model discovery and runtime provenance without a network."""

import pytest


def test_pin_is_read_and_source_digest_excludes_bytecode(tmp_path, monkeypatch):
    from aiw_scoring import step_scorer_start as start

    monkeypatch.setattr(start, "REPO", tmp_path)
    monkeypatch.setattr(start, "PLATFORM_ROOT", tmp_path)
    (tmp_path / ".python-version").write_text("0.0.0\n")
    with pytest.raises(ValueError, match="preflight_failed: interpreter_version_mismatch"):
        start.preflight("https://synthetic.invalid", "stub", "synthetic")
    source = tmp_path / "src/aiw_scoring"
    source.mkdir(parents=True)
    (source / "module.py").write_text("before")
    monkeypatch.setattr(start.subprocess, "check_output", lambda *a, **kw: b"a" * 40)
    before = start.provenance()
    (source / "__pycache__").mkdir()
    (source / "__pycache__/module.pyc").write_bytes(b"ignored")
    assert start.provenance() == before
    (source / "module.py").write_text("after")
    assert start.provenance()["src_sha256"] != before["src_sha256"]
