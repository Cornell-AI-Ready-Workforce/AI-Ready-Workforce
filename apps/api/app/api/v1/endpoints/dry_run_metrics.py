"""Dry-run metrics endpoint — CSV export for the evidence memo.

One reviewer-facing endpoint that emits the per-session aggregate the
runbook (G8) feeds into the post-dry-run memo. Returned as
``text/csv`` with a Content-Disposition attachment header so it
downloads cleanly from a browser when an admin clicks through.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from app.api.deps import require_roles
from app.core.security import UserContext
from app.repositories.audit import audit
from app.services.dry_run_metrics import compute_session_metrics, metrics_to_csv


router = APIRouter(prefix="/v1/dry-run-metrics", tags=["dry-run-metrics"])


@router.get("/sessions.csv", response_class=Response)
def export_session_metrics_csv(
    user: UserContext = Depends(
        require_roles("admin", "hiring_manager", "hiring_specialist")
    ),
) -> Response:
    rows = compute_session_metrics(user.tenant_id)
    body = metrics_to_csv(rows)
    audit(
        user,
        "export",
        "dry_run_metrics",
        "sessions.csv",
        {"rows": len(rows)},
    )
    return Response(
        content=body,
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="dry-run-sessions.csv"',
        },
    )
