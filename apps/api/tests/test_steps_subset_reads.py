"""A stored steps_v1 row of a unit that scores a subset of the 4 dimensions (L760) serves and exports.

The staff report, the employer report, both research exports, the operator candidate data and the run CSV read
the row without an error and without an invented value: the dimensions it scored, and no overall score. The
self-reflection status gets no overall either. Synthetic data only.
"""

from __future__ import annotations

import csv
import io
import logging
from uuid import UUID

import pytest

from research_export_helpers import export_job, research_export_storage

from app.schemas.contracts import Interpretation, Report
from app.services.steps_feedback import steps_reflection_fields
from helpers import persist_scored_result, steps_score
from test_steps_stored_rows import _reads
from test_ws19_research_exports import _seed_attempt_pair

# Imported pytest fixtures: listing them marks the imports as used.
__all__ = ["export_job", "research_export_storage"]

pytestmark = pytest.mark.usefixtures("research_export_storage")


def _store(client, admin_headers):
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    session_id = UUID(session_ids[0])
    score = steps_score(session_id, levels={"description": 4})
    persist_scored_result(session_id, score, report=Report(
        session_id=session_id, score_result=score, interpretation=Interpretation(summary="Stored steps report."),
    ))
    return run["id"], session_ids[0]


def test_a_stored_subset_row_serves_and_exports_without_an_overall(
    client, reviewer_headers, admin_headers, operator_headers, monkeypatch, caplog
):
    caplog.set_level(logging.WARNING, logger="aiw.research_exports")
    run_id, session_id = _store(client, admin_headers)
    reads = _reads(
        client, run_id, session_id, reviewer_headers=reviewer_headers, admin_headers=admin_headers,
        operator_headers=operator_headers, monkeypatch=monkeypatch, caplog=caplog,
    )
    assert reads["score_record_refusals"] == [] and reads["export_diagnostics"] == []
    for name in ("report", "employer_report"):
        status, result = reads[name]
        result = result.get("report", {}).get("score_result", result)
        assert status == 200 and result["overall_score"] is None
        assert result["dimension_scores"] == {"description": 0.8}
    summary = reads["employer_report"][1]["summary"]
    assert summary["overall_score"] is None and [row["key"] for row in summary["dimensions"]] == ["description"]
    status, files = reads["derived_export"]
    [row] = files["records/scores.jsonl"]
    assert status == 200 and row["scored_primary_dimensions"] == "description"
    assert row["overall_score"] == {"display_whole_number_out_of_5": None, "raw_0_1": None}
    assert row["dimension_scores"] == {"description": {"display_whole_number_out_of_5": 4, "raw_0_1": 0.8}}
    assert list(row["session_record"]["dimensions"]) == row["session_record"]["dimension_order"] == ["description"]
    assert reads["raw_export"][0] == 200
    status, files = reads["candidate_data"]
    [row] = files["organizations/0001/tables/score_results.jsonl"]
    assert status == 200 and row["overall_score"] is None and row["dimension_scores"] == {"description": 0.8}


def test_the_run_csv_of_a_subset_row_has_its_dimension_and_no_other(client, admin_headers, monkeypatch):
    import test_ws16_r5_exports as exports

    monkeypatch.setattr(exports, "steps_score", lambda session_id: steps_score(session_id, levels={"description": 4}))
    run, session_id = exports._create_scored_run(client, admin_headers, monkeypatch)
    response = client.get(f"/v1/assessment-runs/{run['id']}/export.csv", headers=admin_headers)
    assert response.status_code == 200, response.text
    [row] = list(csv.DictReader(io.StringIO(response.text)))
    assert row["session_id"] == session_id and row["scoring_protocol"] == "steps_v1"
    assert (row["description_score"], row["task1_description_level"]) == ("4", "4")
    for key in ("delegation", "discernment", "diligence"):
        assert row[f"{key}_score"] == row[f"task1_{key}_level"] == ""
    assert row["task1_overall_5dim"] == row["task1_overall_shown"] == ""


@pytest.mark.parametrize(("levels", "overall"), [({"description": 4}, None),
                                                 ({"delegation": 4, "description": 3, "discernment": 4,
                                                   "diligence": 5}, 4)])
def test_the_self_reflection_status_shows_an_overall_only_for_four_dimensions(levels, overall):
    score = steps_score(UUID(int=7), levels=levels)
    report = Report(session_id=score.session_id, score_result=score, interpretation=Interpretation(summary="x"))
    fields = steps_reflection_fields(None, report, improvement_bonus=False, required=False)
    assert fields["overall_score_out_of_5"] == overall
