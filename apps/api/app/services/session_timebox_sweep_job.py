"""Session timebox sweep job adapter."""

from __future__ import annotations

from typing import Any

from app.models.jobs import JobRunModel


def _handle_session_timebox_sweep(job: JobRunModel) -> dict[str, Any]:
    from app.services.session_timebox_sweep import sweep_current_tenant

    return sweep_current_tenant()
