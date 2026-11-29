"""Candidate debrief read for ``scripts/assessment_run_smoke.py``."""

from __future__ import annotations

import requests


def request_candidate_debrief(
    api_base_url: str,
    candidate_token: str,
    session_id: str,
) -> requests.Response:
    session_url = f"{api_base_url.rstrip('/')}/v1/assessment-sessions/{session_id}"
    headers = {"Authorization": f"Bearer {candidate_token}"}
    response = requests.get(f"{session_url}/debrief", headers=headers, timeout=15)
    if response.status_code == 409 and response.json().get("detail") == "self_assessment_required":
        saved = requests.post(
            f"{session_url}/self-assessment",
            headers=headers,
            json={"rating": 3, "comment": None},
            timeout=15,
        )
        if saved.status_code != 201 and not (
            saved.status_code == 409
            and saved.json().get("detail") == "self_assessment_already_recorded"
        ):
            raise RuntimeError(f"self_assessment failed: status={saved.status_code}")
        response = requests.get(f"{session_url}/debrief", headers=headers, timeout=15)
    return response
