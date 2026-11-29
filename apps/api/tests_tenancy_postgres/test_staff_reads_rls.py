"""Exercise the staff view joins through the non-owner role and forced RLS."""
import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_staff_views_preserve_tenant_scope(runtime_role_url):
    api = Path(__file__).resolve().parents[1]
    script = textwrap.dedent('''
        from datetime import datetime, timezone
        from uuid import UUID, uuid4
        from sqlalchemy import select
        from fastapi import HTTPException
        import pytest
        from app.db.router import get_session_for_tenant
        from app.models.sessions import SessionModel
        from app.repositories.sql_store import ScoreServingIntegrityError
        from app.core.principal_context import PrincipalContext, with_principal
        from app.services import (
            assessment_runs,
            employer_read_models,
            submission_reviews,
            assessment_runs_records as run_records,
        )
        from app.services.org_directory import ensure_organization
        from app.services.participant_identity import participant_identities_by_session
        from app.repositories.runtime import scoring_repository, session_repository
        from app.repositories.store import store
        from app.core.security import UserContext
        from app.api.v1.endpoints.appeals import list_appeals
        from test_staff_read_queries import seed_staff_run, staff_views, VIEWS

        home, other = 'staff-a-' + uuid4().hex[:8], 'staff-b-' + uuid4().hex[:8]
        employer_read_models._now = lambda: datetime(2026, 10, 18, tzinfo=timezone.utc)
        ensure_organization(home)
        ensure_organization(other)
        def principal(tenant):
            return with_principal(PrincipalContext(tenant, 'staff', 'staff', ('admin',)))
        with principal(home):
            template, run = seed_staff_run(2, tenant_id=home)
            views = staff_views(run, template, home)
            expected = {view: views[view]() for view in VIEWS}
            own_rows = run_records._participant_payloads(run.id, home)
            own_id = UUID(own_rows[0]['session_id'])
            candidate = UserContext(role='candidate', user_id=str(own_id), organization_id=home, org_slug=home)
            own_appeals = list_appeals(candidate)
            assert len(own_appeals.items) == 1
            own_median = submission_reviews._cohort_median(home)
        with principal(other):
            _, foreign_run = seed_staff_run(2, tenant_id=other)
            foreign_rows = run_records._participant_payloads(foreign_run.id, other)
            foreign_id = UUID(foreign_rows[0]['session_id'])
            for row in store.appeal_requests.values_where(tenant_id=other):
                store.appeal_requests[row['id']] = {**row, 'candidate_id': str(own_id)}
            assert scoring_repository.get_reports([foreign_id], tenant_id=other)
            foreign_review = store.submission_reviews.values_where(tenant_id=other, session_id=str(foreign_id))[0]
            store.submission_reviews[foreign_review['id']] = foreign_review | {
                'reviewer_id': 'foreign-only',
                'dimension_scores': [{'name': 'Foreign only', 'score': 5, 'weight': 100}],
            }
            assert employer_read_models.reviewer_profile(other, 'foreign-only').queue.done_count == 1
            assert employer_read_models.anchor_detail(other, 'foreign_only').histogram[-1] == 1
        with principal(home):
            for view in VIEWS:
                assert views[view]() == expected[view], view
            assert list_appeals(candidate) == own_appeals
            assert submission_reviews._cohort_median(home) == own_median
            for call in (lambda: employer_read_models.reviewer_profile(home, 'foreign-only'),
                         lambda: employer_read_models.anchor_detail(home, 'foreign_only')):
                with pytest.raises(HTTPException) as error:
                    call()
                assert error.value.status_code == 404
            assert set(scoring_repository.get_reports([own_id, foreign_id], tenant_id=home)) == {own_id}
            assert not participant_identities_by_session(home, {foreign_id})
            selection = select(SessionModel.id).where(SessionModel.id.in_([str(own_id), str(foreign_id)]))
            assert set(scoring_repository.get_reports(selection, tenant_id=home)) == {own_id}
            assert set(participant_identities_by_session(home, selection)) == {own_id}
            foreign_selection = select(SessionModel.id).where(SessionModel.id == str(foreign_id))
            assert not scoring_repository.get_reports(foreign_selection, tenant_id=home)
            assert not participant_identities_by_session(home, foreign_selection)
            assert not submission_reviews._has_assessment_participant(foreign_id, home)
            assert submission_reviews._has_assessment_participant(own_id, home)
            foreign = assessment_runs._dashboard_runtime(foreign_rows, home)
            assert all(row['report'] is None and row['score_job'] is None and not row['events']
                       for row in foreign.values())
            source = own_rows[0]
            group = uuid4().hex
            store.assessment_participants[source['id']] = source | {'attempt_group_id': group}
            expected_identity = participant_identities_by_session(home, {own_id})
            assert own_id in expected_identity
        with principal(other):
            foreign_source = foreign_rows[0]
            store.assessment_participants[foreign_source['id']] = foreign_source | {'attempt_group_id': group}
        with principal(home):
            assert participant_identities_by_session(home, {own_id}) == expected_identity
            assert not participant_identities_by_session(home, {foreign_id})
        for tenant, session_id in ((home, own_id), (other, foreign_id)):
            with principal(tenant):
                store.human_reviews[session_id] = dict(session_id=str(session_id), tenant_id=tenant, review_status='pending')
                store.review_queue[session_id] = dict(session_id=str(session_id), tenant_id=tenant,
                    status='open', reason='fixture', created_by='staff',
                    created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc))
        with principal(home):
            reviews, queue = employer_read_models._review_records(home, selection)
            assert set(reviews) == set(queue) == {own_id}
            assert employer_read_models._review_records(home, foreign_selection) == ({}, {})
            # Each #425 read keeps its scope under the non-owner runtime role.
            assert employer_read_models.submission_navigation(home, foreign_id) is None
            assert employer_read_models.submission_navigation(home, UUID(foreign_rows[1]['session_id'])) is None
            assert employer_read_models.submission_navigation(home, own_id)['total'] == 2
            assert employer_read_models.submission_navigation(home, UUID(own_rows[1]['session_id']))['total'] == 2
            queue = employer_read_models.review_queue(home).items
            assert {item.session_id for item in queue} == {UUID(row['session_id']) for row in own_rows}
            assert {item.session_id for item in queue if item.status == 'open'} == {own_id}
            assert employer_read_models.review_queue(home, session_ids=foreign_selection).items == []
            assert {item.session_id for item in employer_read_models.review_queue(home, session_ids=selection).items} == {own_id}
            followup_ids = [own_rows[1]['session_id'], foreign_rows[1]['session_id']]
            followups = employer_read_models._assessment_calibration_followup_items(
                tenant_id=home, current_user_id='staff', session_ids=followup_ids,
            )
            assert {item.session_id for item in followups} == {UUID(own_rows[1]['session_id'])}
            assert employer_read_models._assessment_calibration_followup_items(
                tenant_id=home, current_user_id='staff', session_ids=foreign_selection,
            ) == []
            assert employer_read_models._submitted_review_payloads_by_session(home, foreign_selection) == {}
            assert views['reviewer']().kpis == expected['reviewer'].kpis
            assert views['anchor']().histogram == expected['anchor'].histogram
            assert {row.submission_id for row in views['anchor']().citations} == {row['session_id'] for row in own_rows}
            before_corruption = {view: views[view]() for view in ('dashboard', 'cohorts')}
        with principal(other):
            report = store.reports[foreign_id]
            store.reports[foreign_id] = {**report,
                'score_result': {**report['score_result'], 'id': str(uuid4())}}
            with pytest.raises(ScoreServingIntegrityError):
                employer_read_models._report_facts(other)
        with principal(home):
            facts = employer_read_models._report_facts(home, session_ids=selection)
            foreign_facts = employer_read_models._report_facts(home, session_ids=foreign_selection)
            with get_session_for_tenant(home) as db:
                rows = db.execute(select(facts)).all()
                assert [row.session_id for row in rows] == [str(own_id)]
                assert rows[0].serving_id == rows[0].embedded_id
                assert rows[0].any_result and rows[0].has_report
                assert db.execute(select(foreign_facts)).all() == []
            for view, expected_view in before_corruption.items():
                assert views[view]() == expected_view, view
        with principal(other):
            store.reports[foreign_id] = report
            foreign = store.sessions[foreign_id]
            foreign['instrument_snapshot']['task_prompt'] += '\\x00'
            store.sessions[foreign_id] = foreign
            assert employer_read_models.cases_index(other).items
            from app.services.instrument_snapshot import InstrumentSnapshotError
            malformed = session_repository.get_session(foreign_id).model_copy(update={
                'id': uuid4(),
                'instrument_snapshot': {key: value for key, value in foreign['instrument_snapshot'].items() if key != 'pack'},
            })
            with pytest.raises(InstrumentSnapshotError, match='session_instrument_snapshot_malformed:pack'):
                session_repository.save_session(malformed)
            assert session_repository.get_session(malformed.id) is None
            assert employer_read_models.cases_index(other).items
        with principal(home):
            assert views['cases']() == expected['cases']
            assert views['case_detail']() == expected['case_detail']
    ''')
    env = {**os.environ, "AIW_DATABASE_URL": runtime_role_url, "AIW_MODEL_PROVIDER": "smoke",
           "AIW_SKIP_STARTUP_PROBE": "true",
           "AIW_JWT_SIGNING_KEYS": '{"v1":"' + 'b' * 64 + '"}',
           "AIW_ASSESSMENT_TOKEN_SECRET": "a" * 64,
           "PYTHONPATH": os.pathsep.join((str(api), str(api / "tests")))}
    completed = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=120)
    assert completed.returncode == 0, completed.stdout + completed.stderr
