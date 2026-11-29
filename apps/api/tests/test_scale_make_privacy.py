"""The Make entry points must not echo a family-manifest argument."""

import os
from pathlib import Path
import subprocess

import pytest


@pytest.mark.parametrize("target", ["load-test-local", "db-scale-gate"])
def test_scale_make_targets_do_not_echo_manifest_arguments(tmp_path, target):
    uv = tmp_path / "uv"
    uv.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$SCALE_TEST_ARGS"\n')
    uv.chmod(0o700)
    calls = tmp_path / "calls"
    manifest = "synthetic-sensitive-manifest.yaml"
    result = subprocess.run(["make", "--no-print-directory", target, f"SCALE_ARGS=--family-manifest {manifest}"],
        cwd=Path(__file__).resolve().parents[3], capture_output=True, text=True,
        env={**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"], "SCALE_TEST_ARGS": str(calls)})
    assert result.returncode == 0
    assert manifest in calls.read_text()
    assert manifest not in result.stdout + result.stderr


@pytest.mark.parametrize("target,mode", [("load-test-local", "load"), ("db-scale-gate", "plans")])
def test_scale_makefile_parses_from_another_directory(tmp_path, target, mode):
    makefile = Path(__file__).resolve().parents[3] / "Makefile"
    result = subprocess.run(["make", "--no-print-directory", "-n", "-f", str(makefile), target],
                            cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert f"scale_gate.py {mode}" in result.stdout
