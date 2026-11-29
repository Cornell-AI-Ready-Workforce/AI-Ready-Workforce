"""Dimension bias of a reviewer profile: the reviewer's score minus the served model score, per dimension.

A session whose served score is retired gives no model score to compare with. The rows leave it out, and
retired_score_excluded_count counts it (L541).
"""
from app.db.router import get_session_for_tenant
from app.schemas.employer_reviewer_profile import EmployerReviewerDimBiasRow
from app.services import staff_review_queries


def reviewer_dim_bias(records, tenant_id: str) -> tuple[list[EmployerReviewerDimBiasRow], int]:
    """The dimension bias rows and the number of retired-score sessions they leave out."""
    with get_session_for_tenant(tenant_id) as db:
        aggregates = db.execute(staff_review_queries.dimension_bias(records, tenant_id)).all()
        retired = db.execute(staff_review_queries.retired_score_sessions(records, tenant_id)).scalar_one()
    rows = []
    for name, total, count in sorted(aggregates):
        delta = round(total / count, 2)
        rows.append(EmployerReviewerDimBiasRow(
            label=name, delta=f"{delta:+.2f}", delta_numeric=delta, n=count,
            note="Above tolerance" if abs(delta) > 0.3 else "Within tolerance",
        ))
    return rows, retired
