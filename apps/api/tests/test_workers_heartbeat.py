"""Worker liveness heartbeat file + self-check (audit #17).

The async worker had no container health check, so ECS could not detect a
wedged lease loop: a process that stays alive while ``process_jobs_once`` stalls
looks healthy and is never replaced. The worker now touches a heartbeat file at
the top of every loop iteration, and ``python -m app.workers.heartbeat`` is a
lightweight self-check ECS runs as the container healthCheck.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

from app.workers import heartbeat


def test_heartbeat_is_fresh_after_touch(tmp_path):
    path = tmp_path / "hb"
    heartbeat.touch_heartbeat_file(path)
    assert heartbeat.heartbeat_is_fresh(path, max_age_seconds=30)


def test_heartbeat_is_stale_when_old(tmp_path):
    path = tmp_path / "hb"
    heartbeat.touch_heartbeat_file(path)
    old = path.stat().st_mtime - 10_000
    os.utime(path, (old, old))
    assert not heartbeat.heartbeat_is_fresh(path, max_age_seconds=30)


def test_heartbeat_is_stale_when_missing(tmp_path):
    assert not heartbeat.heartbeat_is_fresh(tmp_path / "nope", max_age_seconds=30)


def test_touch_creates_parent_dirs(tmp_path):
    path = tmp_path / "nested" / "dir" / "hb"
    heartbeat.touch_heartbeat_file(path)
    assert path.exists()


def _stub_settings(path, *, stale_after=180.0):
    return SimpleNamespace(
        worker_heartbeat_file=str(path),
        worker_heartbeat_file_stale_after_seconds=stale_after,
    )


def test_check_returns_zero_when_fresh(tmp_path, monkeypatch):
    path = tmp_path / "hb"
    heartbeat.touch_heartbeat_file(path)
    monkeypatch.setattr(heartbeat, "get_settings", lambda: _stub_settings(path))
    assert heartbeat.check() == 0


def test_check_returns_one_when_stale(tmp_path, monkeypatch):
    path = tmp_path / "hb"
    heartbeat.touch_heartbeat_file(path)
    old = path.stat().st_mtime - 10_000
    os.utime(path, (old, old))
    monkeypatch.setattr(heartbeat, "get_settings", lambda: _stub_settings(path, stale_after=30))
    assert heartbeat.check() == 1


def test_check_returns_one_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(
        heartbeat, "get_settings", lambda: _stub_settings(tmp_path / "absent")
    )
    assert heartbeat.check() == 1
