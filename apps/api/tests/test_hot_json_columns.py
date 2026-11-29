from copy import deepcopy

import pytest
from helpers import steps_score
from session_instrument_fixtures import session_instrument_columns

from app.schemas.cases import CaseSpec
from app.schemas.instrument_integrity import InstrumentSnapshotError, validated_snapshot_case


def snapshot():
    return {**dict.fromkeys((
        'snapshot_version', 'task_family', 'variant', 'task_prompt', 'pack', 'rubric',
        'flow_config', 'attempt', 'simulation_spec', 'session_scoring_policy',
    )), 'case': CaseSpec(tenant_id='tenant_a', title='Case', scenario='Scenario').model_dump(mode='json')}


@pytest.mark.parametrize('corruption,error', [
    ('empty', 'session_instrument_snapshot_missing'),
    ('case_shape', 'session_instrument_snapshot_malformed:case'),
    ('missing_key', 'session_instrument_snapshot_malformed:pack'),
    ('case_tenant', 'session_instrument_snapshot_tenant_mismatch:case'),
    ('alias_only', 'session_instrument_snapshot_integrity_mismatch:case'),
    ('case_schema', 'session_instrument_snapshot_malformed:case'),
    ('missing_case_id', 'session_instrument_snapshot_malformed:case'),
    ('long_title', 'session_instrument_snapshot_malformed:case'),
    ('nul_title', 'session_instrument_snapshot_malformed:case'),
])
def test_write_snapshot_validation_preserves_read_rejections(corruption, error):
    value = snapshot()
    if corruption == 'empty':
        value = {}
    elif corruption == 'case_shape':
        value['case'] = []
    elif corruption == 'missing_key':
        del value['pack']
    elif corruption == 'case_tenant':
        value['case']['tenant_id'] = 'tenant_b'
    elif corruption == 'alias_only':
        value['case']['organization_id'] = value['case'].pop('tenant_id')
    elif corruption == 'missing_case_id':
        del value['case']['id']
    elif corruption == 'long_title':
        value['case']['title'] = 'x' * 256
    elif corruption == 'nul_title':
        value['case']['title'] = 'Case\x00'
    else:
        del value['case']['scenario']
    with pytest.raises(InstrumentSnapshotError, match=error):
        validated_snapshot_case(value, tenant_id='tenant_a')


def test_snapshot_validation_preserves_null_keys_nuls_and_original_json():
    value = snapshot()
    value['pack'] = None
    value['case']['title'] = 'x' * 255
    value['case']['scenario'] += '\x00'
    original = deepcopy(value)
    case = validated_snapshot_case(value, tenant_id='tenant_a')
    assert str(case.id) == value['case']['id']
    assert value == original


@pytest.mark.parametrize('writer', ['map', 'orm'])
def test_score_report_columns_follow_all_orm_write_seams(writer):
    from datetime import datetime, timezone
    from uuid import uuid4

    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import sessionmaker

    from app.models.entities import ReportModel, ScoreResultModel
    from app.repositories.sql_store_domains.maps import SQLPayloadMap, SQLRowMap
    from app.models.sessions import SessionModel
    from app.services.export_serialization import column_names, serialized_mapping, serialized_row

    engine = create_engine('sqlite+pysqlite:///:memory:')
    SessionModel.__table__.create(engine)
    ScoreResultModel.__table__.create(engine)
    ReportModel.__table__.create(engine)
    factory = sessionmaker(engine)
    scores = SQLRowMap(session_factory=factory, model_cls=ScoreResultModel)
    reports = SQLPayloadMap(session_factory=factory, model_cls=ReportModel, key_attr='session_id',
                            payload_attr='payload', uuid_keys=True, tenant_parent=(SessionModel, 'session_id'))
    result = steps_score(uuid4()).model_copy(update={'score_run_id': uuid4()})
    score = {**result.model_dump(mode='json'), 'tenant_id': 'tenant_a'}
    score['session_record'] = {'large': 'a\x00' * 1000}
    report = {'session_id': str(result.session_id), 'tenant_id': 'tenant_a',
              'payload': {'score_result': {'id': str(result.id)}}}
    with factory.begin() as db:
        db.add(SessionModel(id=str(result.session_id), tenant_id='tenant_a', task_family_id=str(uuid4()),
                            **session_instrument_columns('tenant_a'),
                            candidate_id='candidate', status='active', policy={},
                            created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc)))
    if writer == 'map':
        scores[result.id] = score
        reports[result.session_id] = report['payload']
    else:
        with factory.begin() as db:
            db.add(ScoreResultModel(**scores._values_for_write(result.id, score)))
            db.add(ReportModel(**report))
    with factory.begin() as db:
        row = db.get(ScoreResultModel, str(result.id))
        receipt = db.get(ReportModel, str(result.session_id))
        assert receipt.score_result_id == str(result.id)
        assert 'score_result_id' not in serialized_row(receipt)
        assert 'score_result_id' not in serialized_mapping(ReportModel, {
            'session_id': receipt.session_id, 'tenant_id': receipt.tenant_id, 'payload': receipt.payload,
            'projection_version': None, 'stream_position': None,
            'created_at': receipt.created_at, 'updated_at': receipt.updated_at})
        assert 'score_result_id' not in column_names(ReportModel, excluded_columns=frozenset())
        # AF and pipeline rewrites assign both JSON documents through these ORM attributes.
        row.session_record = {**row.session_record, 'adaptive': {'status': 'ready'}}
        receipt.payload = {**receipt.payload, 'updated': datetime.now(timezone.utc).isoformat()}
    with factory() as db:
        assert db.scalar(select(ReportModel.score_result_id)) == str(result.id)
    engine.dispose()


def test_session_first_write_populates_columns_and_later_writes_keep_frozen_values():
    from types import SimpleNamespace

    from app.repositories.session_instrument_write import frozen_instrument_values

    value = snapshot()
    session = SimpleNamespace(instrument_snapshot=value, tenant_id='tenant_a')
    values = frozen_instrument_values(session, None)
    assert values == {'instrument_snapshot': value, 'instrument_case_id': value['case']['id'],
                      'instrument_case_title': value['case']['title'],
                      'instrument_assessment_format': value['case']['assessment_format']}
    row = SimpleNamespace(instrument_snapshot=value, instrument_case_id=value['case']['id'])
    session.instrument_snapshot = {}
    assert frozen_instrument_values(session, row) == {'instrument_snapshot': value}
    # A row the previous image wrote during the roll gains its columns on the next write.
    row.instrument_case_id = None
    assert frozen_instrument_values(session, row) == values
    session.instrument_snapshot = {**value, 'task_prompt': 'Changed'}
    with pytest.raises(ValueError, match='session_instrument_snapshot_immutable'):
        frozen_instrument_values(session, row)


def test_promoted_session_columns_stay_out_of_export_schema_and_records():
    from app.models.sessions import SessionModel
    from app.services.export_serialization import column_names, model_columns, serialized_row

    row = SessionModel(id='session', tenant_id='tenant_a', instrument_case_id='case',
                       instrument_case_title='Case', instrument_assessment_format='case_study')
    excluded = {'instrument_case_id', 'instrument_case_title', 'instrument_assessment_format'}
    assert not excluded.intersection(serialized_row(row))
    assert not excluded.intersection(model_columns(SessionModel))
    assert not excluded.intersection(column_names(SessionModel, excluded_columns=frozenset()))


def test_session_repository_validates_first_write_and_reuses_frozen_columns(monkeypatch):
    from types import SimpleNamespace
    from uuid import uuid4

    from sqlalchemy import create_engine
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import sessionmaker

    from app.models.sessions import SessionModel
    from app.repositories import session_instrument_write
    from app.repositories.sql_store_domains.maps import SQLRowMap
    from app.repositories.sqlalchemy_repositories import SQLAlchemySessionRepository
    from app.schemas.sessions import Session

    engine = create_engine('sqlite+pysqlite:///:memory:')
    SessionModel.__table__.create(engine)
    factory = sessionmaker(engine)
    rows = SQLRowMap(session_factory=factory, model_cls=SessionModel)
    repository = SQLAlchemySessionRepository(SimpleNamespace(sessions=rows))
    session = Session(tenant_id='tenant_a', task_family_id=uuid4(), candidate_id='candidate',
                      instrument_snapshot=snapshot())
    repository.save_session(session)
    stored = rows[session.id]
    assert stored['instrument_case_id'] == session.instrument_snapshot['case']['id']
    assert stored['instrument_case_title'] == session.instrument_snapshot['case']['title']
    assert stored['instrument_assessment_format'] == session.instrument_snapshot['case']['assessment_format']
    malformed = session.model_copy(update={'id': uuid4(), 'instrument_snapshot': {}})
    with pytest.raises(InstrumentSnapshotError, match='session_instrument_snapshot_missing'):
        repository.save_session(malformed)
    def unexpected_validation(*args, **kwargs):
        pytest.fail('immutable snapshot was validated again')
    monkeypatch.setattr(session_instrument_write, 'validated_snapshot_case', unexpected_validation)
    session.instrument_snapshot = {}
    session.status = 'active'
    repository.save_session(session)
    assert rows[session.id]['instrument_case_id'] == stored['instrument_case_id']
    assert rows[session.id]['instrument_snapshot'] == stored['instrument_snapshot']
    for column in ('instrument_case_id', 'instrument_case_title', 'instrument_assessment_format'):
        with pytest.raises(IntegrityError), engine.begin() as connection:
            connection.execute(SessionModel.__table__.update().values({column: None}))
    engine.dispose()


@pytest.mark.parametrize('operation', ['insert', 'update'])
@pytest.mark.parametrize('embedded', [None, {}, {'id': None}, {'id': ''}])
def test_report_write_rejects_missing_result_id_with_actionable_error(operation, embedded):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.models.entities import ReportModel

    engine = create_engine('sqlite+pysqlite:///:memory:')
    ReportModel.__table__.create(engine)
    with sessionmaker(engine)() as db:
        row = ReportModel(session_id='session', tenant_id='tenant_a', payload={'score_result': {'id': 'result'}})
        db.add(row)
        if operation == 'update':
            db.flush()
        row.payload = {'score_result': embedded}
        with pytest.raises(ValueError, match=r'^report_score_result_id_required: persist a serialized Report containing score_result.id$'):
            db.flush()
    engine.dispose()
