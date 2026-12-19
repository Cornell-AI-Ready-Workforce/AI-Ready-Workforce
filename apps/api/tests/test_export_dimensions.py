from __future__ import annotations

import csv
import io
from uuid import UUID

import pytest

from app.repositories.runtime import scoring_repository
from app.services import assessment_runs, cohort_report
from test_steps_dimension_subset import library_named, reference, steps, _score

__all__ = ["steps"]


def test_subset_export_checks_only_scored_skills_in_bulk(steps, monkeypatch):
    unit = library_named("description")
    pair = steps("ai_feedback", unit, reference(unit))
    level = _score(pair["t1"]).session_record.dimensions["description"].level
    calls = []
    original = scoring_repository.get_report

    def counted(session_id):
        calls.append(session_id)
        return original(session_id)

    monkeypatch.setattr(scoring_repository, "get_report", counted)

    def export():
        return assessment_runs.assessment_run_export_csv(run_id=UUID(pair["run"]), tenant_id="tenant_a")

    rows = list(csv.DictReader(io.StringIO(export())))
    assert rows[0]["task1_description_level"] == str(level)
    assert rows[0]["task1_diligence_level"] == rows[0]["task1_overall_shown"] == ""
    assert len(calls) == 0

    records = cohort_report.load_cohort_participant_rows("tenant_a")
    for row in records:
        row.dimension_scores.pop("description", None)
    monkeypatch.setattr(cohort_report, "load_cohort_participant_rows", lambda _: records)
    with pytest.raises(cohort_report.CohortReportStateError, match="missing required cohort"):
        export()
