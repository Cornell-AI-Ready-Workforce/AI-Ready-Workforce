"""Hiring-role review routes serve no model confidence (split from test_submission_review_and_calibration.py, a size-baseline file)."""

from confidence_scan import confidence_leaks, stored_confidences
from test_submission_review_and_calibration import _create_scored_review_session

# Each row: the route, and a check that the response carries score content built from the stored score rows.
# The review names the stored steps_v1 dimensions, so the reviewer profile compares it with the model score.
ROWS = {
    "/v1/submissions/{session_id}": lambda body: body["ai_score"] is not None and body["item"]["score_out_of_5"] is not None,
    "/v1/calibration/cohorts/default": lambda body: body["submissions"][0]["median"] == 4.0,
    "/v1/employer/reviewers/hiring_specialist_1": lambda body: body["queue"]["done_count"] == 1
    and {row["label"] for row in body["dim_bias"]} == {"Delegation", "Description", "Discernment", "Diligence"},
    "/v1/employer/anchors/delegation": lambda body: body["citations"][0]["score"] == 4.0,
}


def test_review_routes_serve_no_model_confidence(client, admin_headers, reviewer_headers):
    session_id = _create_scored_review_session(client, admin_headers, reviewer_headers)
    submitted = client.post(f"/v1/submissions/{session_id}/reviews", headers=reviewer_headers, json={
        "dimension_scores": [
            {"name": "Delegation", "weight": 30, "score": 4},
            {"name": "Description", "weight": 25, "score": 3},
            {"name": "Discernment", "weight": 25, "score": 4},
            {"name": "Diligence", "weight": 20, "score": 5},
        ],
        "decision": "approved",
        "reviewer_note": "Cites the pricing evidence.",
    })
    assert submitted.status_code == 201, submitted.text
    assert stored_confidences(session_id) == [0.0]
    leaks = {}
    for route, carries_score in ROWS.items():
        response = client.get(route.format(session_id=session_id), headers=reviewer_headers)
        assert response.status_code == 200, (route, response.text)
        assert carries_score(response.json()), (route, response.json())
        if found := confidence_leaks(response.json()):
            leaks[route] = found
    assert leaks == {}
