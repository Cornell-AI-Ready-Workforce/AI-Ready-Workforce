"""An imported score version leaves every served read unchanged: the served run stays current.

A version imports onto a session whose served row is moves_v1. Under L539 that row stays stored and every
read of it refuses with scoring_protocol_retired, before and after the import.
"""

from dataclasses import asdict
from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.entities import ScoreResultModel, ScoreRunModel
from app.repositories.runtime import scoring_repository, session_repository
from app.schemas.score_protocols import ScoringBinding, ScoringProtocolRetiredError
from app.schemas.sessions import Session
from app.services import assessment_runs, cohort_report, employer_read_models
from app.services.evaluator_conformance_artifacts import (
    find_score_evaluator_conformance_violations,
    scan_score_evaluator_conformance_artifacts,
)
from app.services.feedback_instances import first_served_feedback
from app.services.instrument_snapshot import build_instrument_snapshot
from bound_family import STUDY1_BINDING
from helpers import create_two_attempt_candidate_workspace_family
from retired_rows import MOVES, detail, store_retired_score
from test_cohort_report import _seed_invitation, _seed_run
from test_score_version_import import TENANT, bundle, entry, post, registered_tenant, served_session  # noqa: F401

VIEWED_AT = datetime(2026, 11, 5, 12, tzinfo=timezone.utc)


def run_session(family, *, attempt=1, prior=None):
    policy = {"raw_content_opt_in": True, "attempt_index": attempt, "feedback_condition": "ai_feedback",
              "attempt_role": "final_memo" if attempt == 2 else "baseline_evidence", "improvement_bonus": True}
    if prior:
        policy["source_session_id"] = str(prior.id)
    snapshot = build_instrument_snapshot(family, tenant_id=TENANT, attempt_index=attempt, session_policy=policy)
    session = Session(task_family_id=family.id, tenant_id=TENANT, candidate_id="candidate_1", status="scored",
                      policy=policy, instrument_snapshot=snapshot, final_response="Final documents")
    session_repository.save_session(session)
    return session


def served_pair(monkeypatch):
    """Task 1 and Task 2 with stored moves_v1 results, as one participant of one run."""
    family = create_two_attempt_candidate_workspace_family()
    # Study 1 sessions froze no scoring unit: they score on the package path, as recovery_day_v1.
    family = family.model_copy(update={"scoring_unit": None, "flow_config": family.flow_config.model_copy(
        update={"scoring_binding": ScoringBinding(**STUDY1_BINDING)})})
    first = run_session(family)
    second = run_session(family, attempt=2, prior=first)
    for session in (first, second):
        store_retired_score(session.id, protocol=MOVES, tenant_id=TENANT)
    run_id, group = _seed_run(), str(uuid4())
    for index, session in enumerate((first, second), 1):
        participant_id = _seed_invitation(
            task_family_id=str(session.task_family_id),
            session_id=str(session.id),
            attempt_group_id=group,
            attempt_index=index,
            run_id=run_id,
        )
        # A viewed debrief needs no self-assessment.
        with SessionLocal() as db:
            db.get(AssessmentParticipantModel, participant_id).debrief_viewed_at = VIEWED_AT
            db.commit()
    # Each debrief read records its view time; a fixed clock keeps the reads comparable.
    monkeypatch.setattr(assessment_runs, "_now", lambda: VIEWED_AT)
    monkeypatch.setattr(employer_read_models, "_now", lambda: VIEWED_AT)
    return first, second, run_id


def _read(call):
    try:
        value = call()
    except ScoringProtocolRetiredError as exc:
        return f"raised {exc}"
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def served_reads(first, second, run_id):
    ids = [first.id, second.id]
    reads = {
        "summaries": lambda: {
            str(key): value.model_dump(mode="json")
            for key, value in scoring_repository.get_reports(ids, tenant_id=TENANT).items()
        },
        "csv": lambda: assessment_runs.assessment_run_export_csv(run_id=UUID(run_id), tenant_id=TENANT),
        "run_dashboard": lambda: assessment_runs.get_assessment_dashboard(run_id=UUID(run_id), tenant_id=TENANT),
        "cohort": lambda: asdict(cohort_report.build_cohort_report(TENANT, run_id)),
        "employer_reports": lambda: employer_read_models.reports_index(TENANT),
        "employer_cohorts": lambda: employer_read_models.cohorts_dashboard(TENANT),
    }
    for index, session in enumerate((first, second), 1):
        reads |= {
            f"score{index}": lambda session=session: scoring_repository.get_score(session.id),
            f"report{index}": lambda session=session: scoring_repository.get_report(session.id),
            f"feedback{index}": lambda session=session: first_served_feedback(tenant_id=TENANT, session_id=session.id),
            f"debrief{index}": lambda session=session: assessment_runs.get_assessment_debrief(
                session_id=session.id, tenant_id=TENANT, candidate_id=session.candidate_id),
        }
    return {name: _read(call) for name, call in reads.items()}


def current_runs(*sessions):
    with SessionLocal() as db:
        return {
            row.session_id: row.id
            for row in db.scalars(select(ScoreRunModel).where(
                ScoreRunModel.session_id.in_([str(session.id) for session in sessions]), ScoreRunModel.is_current))
        }


def test_import_keeps_served_reads_and_the_current_run(client, monkeypatch, operator_headers):
    first, second, run_id = served_pair(monkeypatch)
    served = current_runs(first, second)
    before = served_reads(first, second, run_id)
    assert before["score1"] == before["report2"] == f"raised {detail(MOVES)}"
    violations = find_score_evaluator_conformance_violations(tenant_id=TENANT)
    chunk = bundle([entry(first.id, task=1), entry(second.id, task=2)], [first.task_family_id, second.task_family_id])

    response = post(client, operator_headers, chunk)

    assert response.status_code == 200, response.text
    assert response.json()["counts"]["new"] == 2
    assert served_reads(first, second, run_id) == before
    assert find_score_evaluator_conformance_violations(tenant_id=TENANT) == violations
    assert current_runs(first, second) == served
    with SessionLocal() as db:
        rows = db.scalars(select(ScoreRunModel).where(ScoreRunModel.session_id.in_(served))).all()
    for session_id in served:
        versions = [row for row in rows if row.session_id == session_id and row.mode == "lab_import"]
        assert [(row.is_current, row.status) for row in versions] == [(False, "completed")]
        version = scoring_repository.get_score_for_run(UUID(session_id), versions[0].id)
        assert version.scoring_protocol == "steps_v1" and version.session_record.lab_run_id == "lab-run-1"


def test_imports_never_push_served_rows_out_of_the_conformance_scan(client, monkeypatch, operator_headers):
    first, second, _ = served_pair(monkeypatch)
    session_id, _ = served_session(protocol="steps_v1")
    with SessionLocal() as db:
        row = db.scalars(select(ScoreResultModel).where(ScoreResultModel.session_id == session_id)).one()
        row.trigger_codes = ["llm_parse_failure:data_hygiene"]
        db.commit()
    before = scan_score_evaluator_conformance_artifacts(limit=1, tenant_id=TENANT)
    chunk = bundle([entry(first.id, task=1), entry(second.id, task=2)], [first.task_family_id, second.task_family_id])
    assert post(client, operator_headers, chunk).status_code == 200

    after = scan_score_evaluator_conformance_artifacts(limit=1, tenant_id=TENANT)

    # The newest served steps_v1 row stays in a one-row window, with its current reasons.
    served = [v for v in before.violations if v.artifact_type == "score_result"]
    assert [v.session_id for v in served] == [session_id] and served[0].reasons
    assert after.violations == before.violations and after.score_result_count == 1


def test_a_steps_row_keeps_every_check_except_legacy_dimension_evidence(client):
    session_id, _ = served_session(protocol="steps_v1")
    with SessionLocal() as db:
        row = db.scalars(select(ScoreResultModel).where(ScoreResultModel.session_id == session_id)).one()
        row.dimension_scores = {"delegation": 0.6}
        row.objective_metrics = {"diagnostic": "llm_parse_failure:sql_quality"}
        row.trigger_codes = ["llm_parse_failure:data_hygiene"]
        db.commit()

    scan = scan_score_evaluator_conformance_artifacts(tenant_id=TENANT)

    assert [v.reasons for v in scan.violations if v.session_id == session_id] == [
        [
            "llm_parse_failure:data_hygiene",
            "internal_diagnostic:score_result.objective_metrics.diagnostic:llm_parse_failure:sql_quality",
        ]
    ]
