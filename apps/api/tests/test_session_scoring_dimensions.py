"""Candidate session reads use the scoring unit frozen at launch."""
import pytest

from app.db.session import SessionLocal
from app.models.sessions import SessionModel
from helpers import create_frozen_session
from steps_unit import demo_unit
from test_steps_dimension_subset import library_named, named

FRAMEWORK = ["delegation", "description", "discernment", "diligence"]


@pytest.mark.parametrize(("make_unit", "expected"), [
    (lambda: library_named("description"), ["description"]),
    (lambda: named(*reversed(FRAMEWORK)), FRAMEWORK),
    (demo_unit, FRAMEWORK),
    (None, None),
], ids=["single", "framework-order", "implicit-four", "no-unit"])
def test_candidate_reads_frozen_dimensions(client, candidate_headers, make_unit, expected):
    session = create_frozen_session()
    if make_unit is not None:
        with SessionLocal.begin() as db:
            row = db.get(SessionModel, str(session.id))
            row.instrument_snapshot = {**row.instrument_snapshot, "scoring_unit": make_unit()}

    response = client.get(f"/v1/sessions/{session.id}", headers=candidate_headers)
    assert response.status_code == 200, response.text
    assert response.json()["scoring_dimensions"] == expected
    assert "instrument_snapshot" not in response.json()
    assert "scoring_unit" not in response.json()
