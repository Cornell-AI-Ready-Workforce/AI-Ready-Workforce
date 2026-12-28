"""Offline execution of projected staff reads and their integrity failures."""
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models.assessments import AssessmentParticipantModel
from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
from app.models.sessions import SessionModel
from app.models.score_promotions import ScorePromotionModel
from app.repositories.serving_report_reads import current_serving_reports
from app.repositories.sql_store import SQLStore, ScoreServingIntegrityError
from app.repositories.sql_store_domains.maps import SQLRowMap
from app.services import employer_read_models
from helpers import steps_score
from sqlite_arrays import support_any_id

RUN_INDEX = next(i for i in ScoreResultModel.__table__.indexes if i.name == "uq_score_results_tenant_run")


@pytest.fixture
def projected_store():
    engine = create_engine('sqlite+pysqlite:///:memory:')
    support_any_id(engine)
    for model in (SessionModel, ScoreRunModel, ScoreResultModel, ReportModel, AssessmentParticipantModel, ScorePromotionModel):
        model.__table__.create(engine)
    # The reader tests exercise snapshots created before the per-run index.
    RUN_INDEX.drop(engine)
    factory = sessionmaker(engine)
    identities = []
    for tenant in ('tenant_a', 'tenant_b'):
        sid, run_id, result_id, case_id = (str(uuid4()) for _ in range(4))
        identities.append((sid, result_id, case_id))
        now = datetime.now(timezone.utc)
        score = steps_score(UUID(sid)).model_copy(update={'id': UUID(result_id), 'score_run_id': UUID(run_id)})
        values = SQLRowMap(session_factory=factory, model_cls=ScoreResultModel)._values_for_write(
            result_id, {**score.model_dump(mode='json'), 'tenant_id': tenant})
        with factory.begin() as db:
            db.add(SessionModel(id=sid, tenant_id=tenant, task_family_id=str(uuid4()), candidate_id='candidate',
                                status='scored', policy={}, created_at=now, updated_at=now,
                                instrument_case_id=case_id, instrument_case_title='Frozen title',
                                instrument_assessment_format='case_study',
                                instrument_snapshot={'large': 'a\x00' * 55000}))
            db.add(ScoreRunModel(id=run_id, tenant_id=tenant, session_id=sid, scorer_version='test',
                                rubric_record_id='rubric', rubric_version='v1', status='completed', is_current=True))
            db.add(ScoreResultModel(**values))
            db.add(ReportModel(session_id=sid, tenant_id=tenant,
                               payload={'score_result': {'id': result_id}, 'large': 'a\x00' * 55000}))
    yield factory, identities
    engine.dispose()


def test_staff_reads_use_columns_and_keep_tenant_scope(projected_store, monkeypatch):
    factory, identities = projected_store
    own, foreign = identities
    summaries = current_serving_reports(factory, [own[0], foreign[0]], tenant_id='tenant_a')
    assert set(summaries) == {own[0]}
    assert summaries[own[0]]['score_result']['scoring_protocol'] == 'steps_v1'
    assert summaries[own[0]]['score_result']['overall_score'] == .7
    assert summaries[own[0]]['score_result']['needs_human_review'] is False
    assert summaries[own[0]]['score_result']['trigger_codes'] == []
    monkeypatch.setattr(employer_read_models, 'get_session_for_tenant', lambda tenant: factory())
    sessions = employer_read_models._reportable_sessions('tenant_a')
    assert [str(row.id) for row in sessions] == [own[0]]
    assert employer_read_models._case_for_session(sessions[0]).title == 'Frozen title'
    assert len(employer_read_models._reportable_sessions('tenant_a', limit=10)) == 1
    facts = employer_read_models._report_facts('tenant_a')
    with factory() as db:
        row = db.execute(select(facts)).one()
    assert row.session_id == own[0]
    assert row.case_id == own[2]
    assert row.embedded_id == row.serving_id == own[1]
    assert row.score == .7


@pytest.mark.parametrize('corruption,error', [
    ('missing_report', 'has a completed current result but no report'),
    ('wrong_id', 'report tracks result'),
    ('no_current', 'has score results but no completed current run'),
    ('missing_result', 'has a report but no backing score result'),
])
def test_projected_serving_reads_preserve_integrity_failures(projected_store, corruption, error):
    factory, identities = projected_store
    sid = identities[0][0]
    with factory.begin() as db:
        if corruption == 'missing_report':
            db.delete(db.get(ReportModel, sid))
        elif corruption == 'wrong_id':
            db.get(ReportModel, sid).payload = {'score_result': {'id': str(uuid4())}}
        elif corruption == 'no_current':
            run = db.scalar(select(ScoreRunModel).where(ScoreRunModel.session_id == sid))
            run.is_current = False
        else:
            db.delete(db.get(ScoreResultModel, identities[0][1]))
    with pytest.raises(ScoreServingIntegrityError, match=error):
        current_serving_reports(factory, [sid], tenant_id='tenant_a')


@pytest.mark.parametrize('reader', [
    'current_score_result', 'current_serving_report', 'current_serving_reports', 'score_result_for_run',
])
def test_report_run_belongs_to_the_same_session(projected_store, reader):
    factory, ((sid, rid, _), _) = projected_store
    store = SQLStore(session_factory=factory)
    with factory.begin() as db:
        # Both foreign keys accept a second session of the same tenant.
        other = str(uuid4())
        session = db.get(SessionModel, sid)
        session_values = {column.name: getattr(session, column.name) for column in SessionModel.__table__.columns}
        db.add(SessionModel(**{**session_values, 'id': other}))
        run_id = db.get(ScoreResultModel, rid).score_run_id
        db.get(ScoreRunModel, run_id).session_id = other
    if reader == 'score_result_for_run':
        assert store.score_result_for_run(sid, run_id) is None
    else:
        with pytest.raises(ScoreServingIntegrityError, match='has score results but no completed current run'):
            if reader == 'current_serving_reports':
                store.current_serving_reports([sid], tenant_id='tenant_a')
            else:
                getattr(store, reader)(sid)


DUPLICATE_IDS = [pytest.param(str(UUID(int=1)), id="lower"), pytest.param(str(UUID(int=2**128 - 1)), id="higher")]


def duplicate_result(db, result_id, duplicate_id):
    # Change only the ID. Validation of the score payload must not cause the refusal.
    row = db.get(ScoreResultModel, str(result_id))
    values = {c.name: getattr(row, c.name) for c in ScoreResultModel.__table__.columns}
    db.add(ScoreResultModel(**{**values, "id": duplicate_id}))
    return row.score_run_id


def legacy_duplicate(request, db, result_id, duplicate_id):
    """Simulate the old database only for readers that must reject ambiguous scores."""
    from app.db.session import engine

    assert db.get_bind() is engine and engine.url.database.startswith("aiw_test_")

    def restore_index():
        with engine.begin() as conn:
            table = ScoreResultModel.__table__
            conn.execute(table.delete().where(table.c.id == duplicate_id))
            RUN_INDEX.create(conn, checkfirst=True)

    RUN_INDEX.drop(db.connection())
    request.addfinalizer(restore_index)
    duplicate_result(db, result_id, duplicate_id)


@pytest.mark.parametrize('duplicate_id', DUPLICATE_IDS)
@pytest.mark.parametrize('reader', ['score', 'report', 'history', 'summary', 'selection', 'cohort'])
def test_two_results_for_a_run_are_ambiguous(projected_store, duplicate_id, reader, monkeypatch):
    from app.models.assessments import AssessmentRunModel
    from app.services import cohort_report

    factory, ((sid, rid, _), (foreign, *_)) = projected_store
    with factory.begin() as db:
        AssessmentRunModel.__table__.create(db.get_bind())
        run = duplicate_result(db, rid, duplicate_id)
    store = SQLStore(session_factory=factory)
    monkeypatch.setattr(cohort_report, 'get_session_for_tenant', lambda _key: factory())
    reads = {
        'score': lambda: store.current_score_result(sid),
        'report': lambda: store.current_serving_report(sid),
        'history': lambda: store.score_result_for_run(sid, run),
        'summary': lambda: store.current_serving_reports([sid, foreign], tenant_id='tenant_a'),
        'selection': lambda: store.current_serving_reports(select(SessionModel.id), tenant_id='tenant_a'),
        'cohort': lambda: cohort_report.build_cohort_report('tenant_a'),
    }
    error = cohort_report.CohortReportStateError if reader == 'cohort' else ScoreServingIntegrityError
    with pytest.raises(error, match='^served_score_ambiguous$'):
        reads[reader]()


def test_ambiguity_stays_with_the_selected_session_and_run(projected_store):
    factory, ((sid, rid, _), (_, foreign, _)) = projected_store
    with factory.begin() as db:
        duplicate_result(db, foreign, str(uuid4()))
        prior = str(uuid4())
        db.add(ScoreRunModel(id=prior, tenant_id='tenant_a', session_id=sid, scorer_version='test',
                             rubric_record_id='rubric', rubric_version='v1', is_current=False, status='completed'))
        current = db.get(ScoreResultModel, rid)
        values = {column.name: getattr(current, column.name) for column in ScoreResultModel.__table__.columns}
        for _ in range(2):
            db.add(ScoreResultModel(**{**values, 'id': str(uuid4()), 'score_run_id': prior}))
    store = SQLStore(session_factory=factory)
    assert str(store.current_score_result(sid)['id']) == rid
    assert store.current_serving_report(sid)['score_result']['id'] == rid
    summaries = store.current_serving_reports(select(SessionModel.id), tenant_id='tenant_a')
    assert list(summaries) == [sid]
    assert summaries[sid]['score_result']['id'] == rid
    with pytest.raises(ScoreServingIntegrityError, match='^served_score_ambiguous$'):
        store.score_result_for_run(sid, prior)


@pytest.mark.parametrize('prior', ['matching', 'missing', 'duplicate', 'unrelated_run', 'incomplete_run'])
def test_promoted_summary_requires_the_original_score_from_this_session(projected_store, prior):
    factory, identities = projected_store
    sid, result_id, _ = identities[0]
    original = datetime(2026, 9, 4, 9)
    with factory.begin() as db:
        current = db.get(ScoreResultModel, result_id)
        prior_run = str(uuid4())
        run_session = sid
        if prior == 'unrelated_run':
            run_session = str(uuid4())
            session = db.get(SessionModel, sid)
            values = {column.name: getattr(session, column.name) for column in SessionModel.__table__.columns}
            db.add(SessionModel(**{**values, 'id': run_session}))
        db.add(ScoreRunModel(id=prior_run, tenant_id='tenant_a', session_id=run_session, scorer_version='test',
                             rubric_record_id='rubric', rubric_version='v1', is_current=False,
                             status='failed' if prior == 'incomplete_run' else 'completed'))
        db.add(ScorePromotionModel(tenant_id='tenant_a', session_id=sid, prior_run_id=prior_run,
                                   promoted_run_id=current.score_run_id, saved_report={}))
        if prior != 'missing':
            values = {column.name: getattr(current, column.name) for column in ScoreResultModel.__table__.columns}
            values.update(id=str(uuid4()), score_run_id=prior_run, scored_at=original)
            db.add(ScoreResultModel(**values))
            if prior == 'duplicate':
                db.add(ScoreResultModel(**{**values, 'id': str(uuid4())}))
    if prior == 'matching':
        report = current_serving_reports(factory, [sid], tenant_id='tenant_a')[sid]['score_result']
        assert (report['id'], report['scored_at']) == (result_id, original)
    else:
        with pytest.raises(ScoreServingIntegrityError, match='score_switch_prior_result_missing'):
            current_serving_reports(factory, [sid], tenant_id='tenant_a')
