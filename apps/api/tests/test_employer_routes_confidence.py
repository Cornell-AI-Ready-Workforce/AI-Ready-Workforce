"""Hiring-role employer and run routes serve no model confidence (split from test_employer_read_models.py, a size-baseline file)."""

import csv
import io

from confidence_scan import confidence_leaks, stored_confidences
from test_employer_read_models import (
    _assessment_family,
    _create_assessment_run,
    _score_participant_session,
    _seed_workspace_identity,
)


def _csv_rows(text):
    return list(csv.DictReader(io.StringIO(text)))


# Each row: the route, and a check that the response carries score content built from the stored score rows.
ROWS = {
    "/v1/employer/review-queue": lambda body: body["items"][0]["score_out_of_5"] is not None,
    "/v1/employer/cases": lambda body: any(item["median_score_out_of_5"] is not None for item in body["items"]),
    "/v1/employer/cases/{case_id}": lambda body: body["median_score_out_of_5"] is not None,
    "/v1/employer/cohorts": lambda body: body["cohorts"][0]["scored"] == 1,
    "/v1/assessment-runs/{run_id}": lambda body: body["participants"][0]["overall_score"] is not None,
    "/v1/assessment-runs/{run_id}/export.csv": lambda rows: rows[0]["delegation_score"] != "",
    "/v1/calibration/assessment-sample-status": lambda body: body["scored_assessment_session_count"] == 1,
}


def test_employer_routes_serve_no_model_confidence(client, admin_headers, reviewer_headers):
    _seed_workspace_identity()
    family = _assessment_family()
    seeded = _create_assessment_run(client, admin_headers, title="Cohort", label="Candidate", email="c@example.test",
                                    task_family_id=family.id)
    _score_participant_session(client, reviewer_headers, seeded["participant"])
    assert stored_confidences(seeded["participant"]["session_id"]) == [0.0]
    leaks = {}
    for route, carries_score in ROWS.items():
        path = route.format(case_id=family.case_id, run_id=seeded["run"]["id"])
        response = client.get(path, headers=reviewer_headers)
        assert response.status_code == 200, (route, response.text)
        body = _csv_rows(response.text) if route.endswith(".csv") else response.json()
        assert carries_score(body), route
        if found := confidence_leaks(body):
            leaks[route] = found
    assert leaks == {}
