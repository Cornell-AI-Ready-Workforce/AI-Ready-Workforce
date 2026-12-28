"""Daemon selection and cleanup must stay within the disposable project."""

import os
import subprocess
from unittest.mock import Mock

import pytest

from scripts import scale_local


def test_context_is_pinned_until_cleanup(tmp_path, monkeypatch):
    endpoint = "unix:///var/run/docker.sock"
    monkeypatch.setenv("DOCKER_CONTEXT", "local")
    monkeypatch.delenv("DOCKER_HOST", raising=False)

    def inspect(command, **kwargs):
        if "context" in command:
            assert os.environ["DOCKER_CONTEXT"] == "local"
            return subprocess.CompletedProcess(command, 0, stdout=endpoint)
        assert "DOCKER_CONTEXT" not in os.environ and os.environ["DOCKER_HOST"] == endpoint
        return subprocess.CompletedProcess(command, 0, stdout="")

    monkeypatch.setattr(subprocess, "run", inspect)
    with scale_local.local_stack(tmp_path, Mock()) as project:
        scale_local.check_project(project, starting=False)
    assert os.environ["DOCKER_CONTEXT"] == "local" and "DOCKER_HOST" not in os.environ


@pytest.mark.parametrize("kind", ["container", "network", "volume"])
def test_foreign_label_stops_teardown(kind, monkeypatch):
    monkeypatch.setenv("AIW_SCALE_OWNER", "this-run")

    def inspect(resource, action, *args):
        if resource != kind:
            return ""
        return "id" if action == "ls" else "other-run"

    monkeypatch.setattr(scale_local, "docker_output", inspect)
    with pytest.raises(RuntimeError, match="another run"):
        scale_local.check_project("project", starting=False)


@pytest.mark.parametrize("state", ["foreign", "missing", "inspect failure"])
def test_only_owned_images_are_removed(monkeypatch, state):
    monkeypatch.setenv("AIW_SCALE_OWNER", "this-run")

    def inspect(command, **kwargs):
        if command[-1] == "project-app":
            return subprocess.CompletedProcess(command, 0, stdout="this-run")
        if state == "foreign":
            return subprocess.CompletedProcess(command, 0, stdout="other-run")
        error = "No such image: project-api" if state == "missing" else "inspect failure"
        return subprocess.CompletedProcess(command, 1, stderr=error)

    monkeypatch.setattr(subprocess, "run", inspect)
    run = Mock()
    if state == "missing":
        scale_local.remove_project_images("project", run)
    else:
        with pytest.raises(RuntimeError, match="another run|inspect failure"):
            scale_local.remove_project_images("project", run)
    run.assert_called_once_with(["docker", "image", "rm", "project-app"])


@pytest.mark.parametrize("key", ["PGHOSTADDR", "PGSERVICE"])
def test_database_cannot_be_redirected_by_libpq_environment(monkeypatch, key):
    monkeypatch.setenv(key, "192.0.2.1")
    with pytest.raises(ValueError, match="Compose"):
        scale_local.require_local("database", "postgresql+psycopg://aiw_scale_runtime:x@postgres:5432/aiw_scale_gate")
