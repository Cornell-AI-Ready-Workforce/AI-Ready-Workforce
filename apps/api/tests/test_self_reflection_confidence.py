"""The self-reflection status serves no model confidence (split from test_self_reflection.py, a size-baseline file)."""

from app.schemas.score_protocols import STEPS_CONFIDENCE
from confidence_scan import confidence_leaks, stored_confidences
from helpers import submit_self_assessment
from steps_served import serve_steps
from test_self_reflection import _launch_condition_session, _set_status


def test_reflection_status_serves_no_model_confidence_of_its_stored_score(client, admin_headers, monkeypatch):
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    serve_steps(context["session_id"])
    submit_self_assessment(client, context["session_id"], context["headers"])
    response = client.get(f"/v1/assessment-sessions/{context['session_id']}/self-reflection", headers=context["headers"])
    assert response.status_code == 200, response.text
    # The stored score row holds a confidence value, so an empty scan shows the serving path drops it.
    assert stored_confidences(context["session_id"]) == [STEPS_CONFIDENCE]
    assert response.json()["overall_score_out_of_5"] == 4
    assert confidence_leaks(response.json()) == []
