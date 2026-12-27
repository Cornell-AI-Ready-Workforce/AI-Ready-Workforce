from __future__ import annotations

import csv
import io
from uuid import UUID

import pytest

from app.core.principal_context import PrincipalContext, with_principal
from app.repositories.runtime import scoring_repository
from app.services import assessment_runs, cohort_report
from test_staff_read_queries import seed_staff_run, statements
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


def test_run_export_statement_count_does_not_grow(client):
    with with_principal(PrincipalContext("tenant_a", "staff", "staff", ("admin",))):
        template, run = seed_staff_run(2)
        assessment_runs.assessment_run_export_csv(run_id=run.id, tenant_id="tenant_a")
        small_parameters, large_parameters = [], []
        with statements(parameter_counts=small_parameters) as small:
            assessment_runs.assessment_run_export_csv(run_id=run.id, tenant_id="tenant_a")
        seed_staff_run(18, template=template, run=run)
        with statements(parameter_counts=large_parameters) as large:
            assessment_runs.assessment_run_export_csv(run_id=run.id, tenant_id="tenant_a")
    assert len(small) == len(large), (len(small), len(large))
    assert sum(small_parameters) == sum(large_parameters)
