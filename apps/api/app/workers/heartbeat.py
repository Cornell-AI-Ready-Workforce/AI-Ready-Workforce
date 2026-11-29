"""Worker liveness heartbeat file + container self-check (audit #17).

The main loop touches :func:`touch_heartbeat_file` while every slot progresses
within the configured slot freshness window.
``python -m app.workers.heartbeat`` (run as the worker container
healthCheck) exits 0 while the file is fresh and 1 once it goes stale, so ECS
replaces a stalled worker.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import get_settings


def heartbeat_file_path(settings=None) -> Path:
    settings = settings or get_settings()
    return Path(settings.worker_heartbeat_file)


def touch_heartbeat_file(path: Path, *, now: datetime | None = None) -> None:
    """Record a fresh liveness timestamp, creating the parent dir if needed."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    # Writing the content also bumps mtime, which the freshness check reads.
    path.write_text(stamp, encoding="utf-8")


def heartbeat_is_fresh(path: Path, *, max_age_seconds: float, now: float | None = None) -> bool:
    path = Path(path)
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return False
    return (now if now is not None else time.time()) - mtime <= max_age_seconds


def check() -> int:
    """Container self-check entrypoint: 0 while fresh, 1 once stale/missing."""
    settings = get_settings()
    path = heartbeat_file_path(settings)
    max_age = float(settings.worker_heartbeat_file_stale_after_seconds)
    if heartbeat_is_fresh(path, max_age_seconds=max_age):
        return 0
    print(f"worker heartbeat stale or missing: {path} (max_age={max_age}s)")
    return 1


if __name__ == "__main__":
    raise SystemExit(check())
