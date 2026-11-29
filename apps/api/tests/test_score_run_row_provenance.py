"""WS11 B-2 row-only ScoreRun rubric provenance contract."""

from helpers import ensure_session
from app.services.score_run import RubricProvenance, record_score_run


def test_score_run_serialization_exposes_only_row_rubric_provenance(client) -> None:
    ensure_session("row-only-provenance-session")

    payload = record_score_run(
        tenant_id="tenant_a",
        session_id="row-only-provenance-session",
        scorer_version="ws11-b2",
        rubric=RubricProvenance(
            rubric_record_id="rubric-row-1",
            version="1.7",
            owner_tenant_id="tenant_a",
        ),
    )

    assert payload["rubric_record_id"] == "rubric-row-1"
    assert payload["rubric_version"] == "1.7"
    assert payload["rubric_owner_tenant_id"] == "tenant_a"
    assert {key for key in payload if key.startswith("rubric_")} == {
        "rubric_record_id",
        "rubric_version",
        "rubric_owner_tenant_id",
    }
