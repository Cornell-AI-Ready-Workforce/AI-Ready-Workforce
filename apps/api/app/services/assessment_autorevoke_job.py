"""Assessment autorevoke job adapter."""

from __future__ import annotations

from typing import Any

from app.models.jobs import JobRunModel


def _handle_assessment_autorevoke(job: JobRunModel) -> dict[str, Any]:
    from app.services.assessment_autorevoke import autorevoke_current_tenant

    return {"revoked": autorevoke_current_tenant()}
