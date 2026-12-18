from datetime import datetime, timedelta, timezone

import pytest


@pytest.mark.parametrize("counts", [(6, 5, 1), (6, 1, 1)])
def test_weekly_complementary_suppression_and_whole_percent_shares(counts):
    from app.services.org_dashboard import EmployeeOutcome, aggregate_dashboard

    now = datetime(2026, 9, 30, 12, tzinfo=timezone.utc)
    rows = []
    for week, count in enumerate(counts):
        completed = now - timedelta(days=week * 7)
        for index in range(count):
            rows.append(EmployeeOutcome(
                entered_at=completed - timedelta(minutes=20 + index), completed_at=completed,
                task_1={key: 5 if week == 0 and index == 0 else 3 for key in ("delegation", "description", "discernment", "diligence")},
                task_2={key: 4 for key in ("delegation", "description", "discernment", "diligence")},
            ))
    report = aggregate_dashboard(rows, range_days=30, now=now)
    assert report.score.task_1.share_at_4_plus == (0.08 if counts == (6, 5, 1) else 0.13)
    assert report.score.task_1.disclosure_status == "visible"
    assert report.weeks[0].score.task_1.disclosure_status == ("visible" if counts == (6, 5, 1) else "suppressed")
    assert report.weeks[0].time.disclosure_status == ("visible" if counts == (6, 5, 1) else "suppressed")
    for week in report.weeks[1:3]:
        for stat in (week.score.task_1, week.score.task_2):
            assert stat.disclosure_status == "suppressed"
            assert stat.mean is None
            assert stat.share_at_4_plus is None
        assert week.score.change.disclosure_status == "suppressed"
        assert week.score.change.mean is None
        assert week.time.disclosure_status == "suppressed"
        assert all(getattr(week.time, field) is None for field in ("mean", "median", "p25", "p75"))
    assert report.weeks[-1].time.disclosure_status == "empty"


def test_per_task_and_paired_change_use_their_own_observation_counts():
    from app.services.org_dashboard import EmployeeOutcome, aggregate_dashboard

    now = datetime(2026, 9, 30, 12, tzinfo=timezone.utc)
    rows = [
        EmployeeOutcome(
            entered_at=now - timedelta(minutes=10 + i * 5),
            completed_at=now,
            task_1={k: [1, 2, 3, 4, 5][i] for k in ("delegation", "description", "discernment", "diligence")},
            task_2={k: 5 for k in ("delegation", "description", "discernment", "diligence")} if i < 4 else {},
        )
        for i in range(5)
    ]
    report = aggregate_dashboard(rows, range_days=7, now=now)
    assert report.score.task_1.mean == 3.0
    assert report.score.task_1.share_at_4_plus == 0.4
    assert report.score.task_2.eligible_count == 4
    assert report.score.task_2.mean is None
    assert report.score.change.mean is None
    assert report.weeks[0].score.change.eligible_count == 4
    assert report.weeks[0].score.change.disclosure_status == "suppressed"
    assert report.weeks[0].score.change.mean is None
    assert report.score.change.eligible_count == 4
    rows[-1].task_2 = {k: 4 for k in rows[-1].task_1}
    report = aggregate_dashboard(rows, range_days=7, now=now)
    assert report.score.task_2.mean == 4.8
    assert report.score.change.mean == 1.8
    assert report.weeks[0].score.change.mean == 1.8
    assert report.time.median == 20
    assert report.time.p25 == 15
    assert report.time.p75 == 25
    assert report.dimensions[-1].key == "adaptive_flexibility"
    assert report.dimensions[-1].task_1.mean is None


@pytest.mark.parametrize("count", [4, 5])
def test_completion_and_weekly_suppression_boundary(count):
    from app.services.org_dashboard import EmployeeOutcome, aggregate_dashboard

    now = datetime(2026, 9, 30, 12, tzinfo=timezone.utc)
    scores = {k: 4 for k in ("delegation", "description", "discernment", "diligence", "deliver")}
    rows = [
        EmployeeOutcome(entered_at=now - timedelta(minutes=20), completed_at=now, task_1=scores, task_2=scores)
        for _ in range(count)
    ]
    result = aggregate_dashboard(rows, range_days=30, now=now)
    assert result.hero_completed == count
    assert result.score.task_1.mean == (4.0 if count == 5 else None)
    assert result.score.change.mean == (0.0 if count == 5 else None)
    assert result.weeks[0].score.task_1.mean == (4.0 if count == 5 else None)
    assert result.time.median == (20.0 if count == 5 else None)
    assert result.weeks[-1].time.disclosure_status == "empty"


def test_utc_windows_zero_denominators_partial_attempts_and_first_entry():
    from app.services.org_dashboard import EmployeeOutcome, aggregate_dashboard

    now = datetime(2026, 9, 30, 12, tzinfo=timezone.utc)
    empty = aggregate_dashboard([], range_days=7, now=now)
    assert empty.totals.completion_rate is None
    assert len(empty.daily) == 7
    assert empty.window.start_date.isoformat() == "2026-09-24"
    result = aggregate_dashboard(
        [
            EmployeeOutcome(),
            EmployeeOutcome(entered_at=now),
            EmployeeOutcome(entered_at=now - timedelta(days=8), completed_at=now.replace(hour=0)),
        ],
        range_days=7,
        now=now,
    )
    assert result.hero_completed == 1
    assert result.totals.entered == 1
    assert result.totals.entered_all_time == 2
    assert result.status.model_dump() == {"not_started": 1, "in_progress": 1, "completed": 1, "links_issued": 3}
    assert result.daily[-1].completed == 1


def test_display_scores_keep_dimension_scores_on_the_display_scale():
    from app.services.org_dashboard import display_scores

    assert display_scores({"delegation": 0.8, "description": 0.2, "unknown": 0.6}) == {
        "delegation": 4,
        "description": 1,
    }


def test_deliverable_quality_bands_per_task_show_zeros_and_hide_below_five():
    from app.services.org_dashboard import EmployeeOutcome, aggregate_dashboard

    now = datetime(2026, 9, 30, 12, tzinfo=timezone.utc)
    task_1 = ["strong", "strong", "developing", "not_yet_observed", "strong"]
    rows = [
        EmployeeOutcome(
            entered_at=now - timedelta(minutes=20), completed_at=now,
            task_1_band=band, task_2_band="focus" if index < 4 else None,
        )
        for index, band in enumerate(task_1)
    ] + [EmployeeOutcome(entered_at=now - timedelta(minutes=20), completed_at=now)]
    bands = aggregate_dashboard(rows, range_days=7, now=now).deliverable_quality_bands
    assert bands.task_1.model_dump() == {
        "eligible_count": 5,
        "counts": {"strong": 3, "developing": 1, "focus": 0, "not_yet_observed": 1},
        "disclosure_status": "visible",
    }
    assert bands.task_2.model_dump() == {"eligible_count": 4, "counts": None, "disclosure_status": "suppressed"}


from test_ws23_employee_links import employee_assignment as employee_assignment, upload_employees
from test_ws23_scenarios import scenario_library as scenario_library


def seed_dashboard_attempt(db, participant, *, entered, completed, level=4, current=True, score_status='completed'):
    from session_instrument_fixtures import session_instrument_columns
    from uuid import uuid4
    from helpers import steps_score
    from app.models.sessions import SessionModel
    from app.models.events import EventLogModel
    from app.models.entities import ScoreRunModel, ScoreResultModel

    session_id = str(uuid4())
    db.add(SessionModel(id=session_id, tenant_id=participant.organization_id, task_family_id=participant.task_family_id,
        **session_instrument_columns(participant.organization_id),
        candidate_id=participant.launch_metadata['candidate_id'], status='submitted' if completed else 'active',
        policy={}, created_at=entered-timedelta(days=10), updated_at=entered))
    db.flush()
    participant.session_id = session_id
    participant.submitted_at = completed
    # Client clocks and untrusted events must not determine the first workspace entry.
    for position, (trust, actor, producer, at) in enumerate([
        ('client_asserted', 'candidate', 'session_ingest', entered-timedelta(days=2)),
        ('server_authoritative', 'system', 'session_lifecycle', entered),
        ('server_authoritative', 'system', 'session_lifecycle', entered+timedelta(minutes=2)),
    ], 1):
        db.add(EventLogModel(id=str(uuid4()), tenant_id=participant.organization_id, session_id=session_id,
            event_type='session_started', payload={}, created_at=at, occurred_at=at-timedelta(days=5),
            schema_version='0.3.0', stream_position=position, actor=actor, producer=producer, trust_class=trust,
            producer_event_id=str(uuid4())))
    run_id = str(uuid4())
    db.add(ScoreRunModel(id=run_id, tenant_id=participant.organization_id, session_id=session_id,
        scorer_version='test', rubric_record_id='test', rubric_version='test', status=score_status, is_current=current))
    db.flush()
    score = steps_score(session_id, levels=dict.fromkeys(('delegation', 'description', 'discernment', 'diligence'), level))
    db.add(ScoreResultModel(id=str(uuid4()), tenant_id=participant.organization_id, session_id=session_id,
        score_run_id=run_id, objective_metrics={}, overall_score=score.overall_score, dimension_scores=score.dimension_scores,
        scoring_protocol='steps_v1', session_record=score.session_record.model_dump(mode='json'),
        confidence=score.confidence, needs_human_review=False, scorer_version=score.scorer_version, rubric_version='test',
        task_family_version='test', model_id='test', llm_traces=[], dimension_evidence={}, trigger_codes=[], trigger_impacts=[]))
    return run_id


@pytest.mark.parametrize('count', [4, 5])
def test_live_population_current_scores_entry_and_scenario_suppression(client, operator_headers, employee_assignment, count):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel
    from app.models.entities import ScoreRunModel

    org, assignment = employee_assignment
    now = datetime.now(timezone.utc)
    response = upload_employees(client, operator_headers, org, assignment['scenario_id'],
        ('email\n' + ''.join(f'p{i}@acme.example\n' for i in range(count))).encode())
    assert response.status_code == 201, response.text
    with SessionLocal.begin() as db:
        rows = list(db.scalars(select(AssessmentParticipantModel).where(AssessmentParticipantModel.run_id == assignment['run_id'])))
        runs = [seed_dashboard_attempt(db, p, entered=now-timedelta(minutes=30), completed=now-timedelta(minutes=10),
                    level=4 if i == 0 else 5, score_status='failed' if i == count-1 else 'completed')
                for i, p in enumerate(rows)]
    path = f"/v1/operator/organizations/{org['organization_id']}/portal-view/dashboard?group=scn:{assignment['scenario_id']}"
    before = client.get(path, headers=operator_headers)
    assert before.status_code == 200, before.text
    report = before.json()
    assert report['totals']['invited'] == count
    assert report['hero_completed'] == count
    assert report['score']['task_1']['eligible_count'] == count-1
    assert report['score']['task_1']['mean'] is None
    assert report['deliverable_quality_bands']['task_1'] == {
        'eligible_count': count-1, 'counts': None, 'disclosure_status': 'suppressed'}
    # Delayed scoring changes the score in the completion cohort, not completion or entry dates.
    with SessionLocal.begin() as db:
        db.get(ScoreRunModel, runs[-1]).status = 'completed'
    after = client.get(path, headers=operator_headers).json()
    assert after['daily'] == report['daily']
    assert after['score']['task_1']['mean'] == (4.8 if count == 5 else None)
    assert after['time']['median'] == (20 if count == 5 else None)
    # The AI Fluency Scorer has no adaptive flexibility score and no Deliverable Quality band.
    assert after['dimensions'][-1]['task_1']['eligible_count'] == 0
    assert after['dimensions'][-1]['task_1']['mean'] is None
    assert after['deliverable_quality_bands']['task_1']['counts'] == (
        {'strong': 0, 'developing': 0, 'focus': 0, 'not_yet_observed': 5} if count == 5 else None)
    with SessionLocal.begin() as db:
        db.get(ScoreRunModel, runs[-1]).is_current = False
    stale = client.get(path, headers=operator_headers).json()
    assert stale['score']['task_1']['eligible_count'] == count-1
    assert client.get(path.replace(assignment['scenario_id'], '00000000-0000-0000-0000-000000000000'), headers=operator_headers).status_code == 404
    default = client.get(path.split('?')[0], headers=operator_headers).json()
    assert default['group'] == 'scn:' + assignment['scenario_id']


def test_all_required_attempts_mixed_scenarios_and_excluded_employee_rows(client, operator_headers, employee_assignment):
    from uuid import uuid4
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.assessments import (
        AssessmentParticipantModel,
        AssessmentRunModel,
    )
    from app.models.instruments import (
        TaskFamilyModel,
    )
    from app.models.sessions import (
        SessionModel,
    )

    org, assignment = employee_assignment
    tenant_id = org['organization_id']
    now = datetime.now(timezone.utc)
    assert upload_employees(client, operator_headers, org, assignment['scenario_id'],
        b'email\nfirst@acme.example\npreview@acme.example\nrevoked@acme.example\nvoid@acme.example\n').status_code == 201
    with SessionLocal.begin() as db:
        # A second library family from the same public instrument creates a distinct scenario.
        source = db.get(TaskFamilyModel, assignment['scenario_id'])
        second_id = str(uuid4())
        payload = {column.key: getattr(source, column.key) for column in TaskFamilyModel.__table__.columns}
        db.add(TaskFamilyModel(**{**payload, 'id': second_id}))
        rows = list(db.scalars(select(AssessmentParticipantModel).where(AssessmentParticipantModel.run_id == assignment['run_id']).order_by(AssessmentParticipantModel.participant_email)))
        first = next(row for row in rows if row.participant_email == 'first@acme.example')
        first_id = first.id
        first.attempt_group_id = str(uuid4())
        first.attempt_index = 1
        first.attempt_role = 'baseline'
        db.get(AssessmentRunModel, assignment['run_id']).attempt_keys = ['attempt_1', 'attempt_2']
        for row in rows:
            seed_dashboard_attempt(db, row, entered=now-timedelta(minutes=50), completed=now-timedelta(minutes=30))
            if row.participant_email.startswith('preview'):
                row.is_preview = True
            if row.participant_email.startswith('revoked'):
                row.revoked_at = now
            if row.participant_email.startswith('void'):
                db.get(SessionModel, row.session_id).status = 'void'
    assert client.put(f'/v1/operator/scenarios/{second_id}/registration', headers=operator_headers,
        json={'slug':'second-smoke', 'availability':'all'}).status_code == 200
    second = client.post(f'/v1/operator/organizations/{tenant_id}/scenarios',
        headers={**operator_headers,'Idempotency-Key':'second'}, json={'scenario_id':second_id})
    assert second.status_code == 201, second.text
    assert upload_employees(client, operator_headers, org, second_id, b'second@acme.example\n',key='second').status_code == 201
    dashboard = f'/v1/operator/organizations/{tenant_id}/portal-view/dashboard'
    report = client.get(dashboard+'?group=all', headers=operator_headers)
    assert report.status_code == 200, report.text
    report = report.json()
    assert report['totals']['invited'] == 2
    assert report['hero_completed'] == 0  # Baseline alone cannot complete a two-attempt run.
    assert report['status']['in_progress'] == 1
    assert len(report['split']) == 2 and all(row['label'] == 'staff.csv' for row in report['split'])
    for scores in [report['score'], *report['dimensions'], *(week['score'] for week in report['weeks'])]:
        assert scores['scenario_names']
        assert scores['task_1']['disclosure_status'] == 'mixed_scenarios'
        assert scores['task_1']['mean'] is None
        assert scores['task_1']['share_at_4_plus'] is None
        assert scores['change']['mean'] is None
    for task in ('task_1', 'task_2'):
        assert report['deliverable_quality_bands'][task]['disclosure_status'] == 'mixed_scenarios'
        assert report['deliverable_quality_bands'][task]['counts'] is None
    assert client.get(dashboard,headers=operator_headers).json()['group'] == 'scn:'+assignment['scenario_id']
    with SessionLocal.begin() as db:
        root = db.get(AssessmentParticipantModel, first_id)
        child_id = str(uuid4())
        fields = {column.key: getattr(root, AssessmentParticipantModel.__mapper__.get_property_by_column(column).key) for column in AssessmentParticipantModel.__mapper__.columns}
        fields.pop('tenant_id')
        child = AssessmentParticipantModel(**{**fields, 'id':child_id, 'organization_id':tenant_id,
            'session_id':None,'attempt_index':2, 'attempt_role':'transfer','launch_token_hash':uuid4().hex * 2})
        db.add(child)
        db.flush()
        seed_dashboard_attempt(db, child, entered=now-timedelta(minutes=20), completed=now-timedelta(minutes=10))
    completed = client.get(dashboard+'?group=scn:'+assignment['scenario_id'],headers=operator_headers).json()
    assert completed['hero_completed'] == 1
    assert completed['totals']['invited'] == 1
    assert completed['score']['change']['eligible_count'] == 1
    assert completed['time']['eligible_count'] == 1
    with SessionLocal.begin() as db:
        db.get(AssessmentParticipantModel, child_id).revoked_at = now
    assert client.get(dashboard+'?group=scn:'+assignment['scenario_id'],headers=operator_headers).json()['hero_completed'] == 0


@pytest.mark.parametrize("operator", [False, True], ids=["staff", "operator"])
def test_dashboard_rejects_ambiguous_scores_without_exposing_details(
    client, operator_headers, employee_assignment, monkeypatch, operator,
):
    from app.repositories.score_run_results import AmbiguousScoreResult
    from app.services import org_dashboard
    from test_ws23_staff_auth import add_staff, bearer, complete

    org, _ = employee_assignment
    if operator:
        path = f"/v1/operator/organizations/{org['organization_id']}/portal-view/dashboard"
        headers = operator_headers
    else:
        path = "/v1/org-portal/dashboard"
        headers = bearer(complete(client, add_staff(client, operator_headers, org)))

    def ambiguous(db, tenant_id):
        raise AmbiguousScoreResult()

    monkeypatch.setattr(org_dashboard, "employee_population", ambiguous)
    response = client.get(path, headers=headers)
    assert response.status_code == 409
    assert response.json()["detail"] == "Dashboard data is inconsistent. Retry scoring for affected sessions or contact support."
    assert "served_score_ambiguous" not in response.text


def test_org_dashboard_serves_no_model_confidence_of_its_stored_scores(client, operator_headers, employee_assignment):
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentParticipantModel
    from app.schemas.score_protocols import STEPS_CONFIDENCE
    from confidence_scan import confidence_leaks, stored_confidences
    from test_ws23_staff_auth import add_staff, bearer, complete

    org, assignment = employee_assignment
    now = datetime.now(timezone.utc)
    emails = ''.join(f'p{i}@acme.example\n' for i in range(5))
    assert upload_employees(client, operator_headers, org, assignment['scenario_id'], f'email\n{emails}'.encode()).status_code == 201
    with SessionLocal.begin() as db:
        rows = list(db.scalars(select(AssessmentParticipantModel).where(AssessmentParticipantModel.run_id == assignment['run_id'])))
        for row in rows:
            seed_dashboard_attempt(db, row, entered=now-timedelta(minutes=30), completed=now-timedelta(minutes=10))
        session_ids = [row.session_id for row in rows]
    # The stored score rows hold confidence values, so an empty scan shows the serving path drops them.
    assert stored_confidences(*session_ids) == [STEPS_CONFIDENCE] * 5
    response = client.get('/v1/org-portal/dashboard', headers=bearer(complete(client, add_staff(client, operator_headers, org))))
    assert response.status_code == 200, response.text
    assert response.json()['score']['task_1']['mean'] == 4.0
    assert confidence_leaks(response.json()) == []
