"""The cohort report serves no model confidence (split from test_cohort_report.py, a size-baseline file)."""

from confidence_scan import confidence_leaks, stored_confidences
from test_cohort_report import _seed_cohort_session


def test_cohort_report_serves_no_model_confidence(client, hiring_specialist_headers):
    # Five scored people reach the reporting floor, so the unit group publishes its score statistics.
    session_ids = [_seed_cohort_session(status="scored", unit="Operations", levels={}) for _ in range(5)]
    assert stored_confidences(*session_ids) == [0.0] * 5
    response = client.get("/v1/analytics/cohort-report", headers=hiring_specialist_headers)
    assert response.status_code == 200, response.text
    assert response.json()["by_unit"][0]["dimension_averages"]
    assert confidence_leaks(response.json()) == []
