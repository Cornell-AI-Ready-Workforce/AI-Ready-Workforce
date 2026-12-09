"""Post-roll one-shot version guards accept their own revision and each later one in the chain."""
import re

from alembic.script import ScriptDirectory
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import SessionLocal
from scripts.check_migration_head import API_DIR
from test_hot_json_migration import transactions

REVISIONS = ScriptDirectory(str(API_DIR / 'alembic')).iterate_revisions(
    'head', '20261102_0001_scenario_revs', inclusive=True)
MIGRATION_CHAIN = tuple(reversed([revision.revision for revision in REVISIONS]))
# Diagnostics ship with support for all three revisions before the first can become head.
JOB_DATABASE_REVISIONS = (
    '20261209_0001_job_status_checks',
    '20261209_0002_job_attempt_rules',
    '20261209_0003_dispatch_summary',
)
CHAIN = MIGRATION_CHAIN + tuple(revision for revision in JOB_DATABASE_REVISIONS if revision not in MIGRATION_CHAIN)
ASSIGNMENT_MODES = '20261110_0003_assignment_modes'
JUDGE_CHECKPOINTS = '20261111_0001_judge_checkpoints'
CALL_METRICS = '20261113_0001_call_metrics'
# (file, guard count, first accepted index, last accepted revision; None follows the current head)
POST_ROLL = (('revision-format-backfill.sql', 1, 1, ASSIGNMENT_MODES),
             ('revision-format-validate.sql', 1, 1, ASSIGNMENT_MODES),
             ('hot-json-columns-backfill.sql', 2, 2, ASSIGNMENT_MODES),
             ('hot-json-columns-not-null.sql', 1, 2, ASSIGNMENT_MODES),
             ('hot-json-columns-validate.sql', 2, 2, ASSIGNMENT_MODES),
             ('rubric-global-read.sql', 1, 3, None),
             ('lifecycle-census-read.sql', 1, 5, None),
             ('orphan-job-attempts.sql', 1, 6, None),
             ('score-publication-read.sql', 1, 7, None),
             ('library-org-read.sql', 1, 7, None),
             ('retirement-census-read.sql', 1, 7, None),
             ('recovery-day-open-pairs-read.sql', 1, 7, None),
             ('latency-census-read.sql', 1, 7, None),
             ('scoring-latency-census-read.sql', 1, 7, None),
             ('edit-failure-census-read.sql', 1, CHAIN.index(CALL_METRICS), None),
             ('assistant-cache-census-read.sql', 1, CHAIN.index(CALL_METRICS), None),
             ('unit-pin-census-read.sql', 1, CHAIN.index(CALL_METRICS), None))
GUARD = re.compile(r'DO \$\$ BEGIN\n {4}IF \(SELECT count\(\*\).*?FROM alembic_version\) THEN\n.*?END \$\$;', re.S)


def _guards(name):
    return [guard for body in transactions(name) for guard in GUARD.findall(body)]


@pytest.mark.parametrize('name,count,first,last', POST_ROLL)
def test_post_roll_guard_accepts_later_revisions_and_rejects_others(client, name, count, first, last):
    guards = _guards(name)
    assert len(guards) == count == ''.join(transactions(name)).count('FROM alembic_version')
    stop = CHAIN.index(last) + 1 if last is not None else len(CHAIN)
    accepted = CHAIN[first:stop]
    allowed = ', '.join(accepted)
    with SessionLocal() as db:
        connection = db.connection()

        def check(versions, accepted):
            connection.execute(text('DELETE FROM alembic_version'))
            for version in versions:
                connection.execute(text('INSERT INTO alembic_version (version_num) VALUES (:v)'), {'v': version})
            for guard in guards:
                if accepted:
                    connection.exec_driver_sql(guard)
                else:
                    with pytest.raises(DBAPIError, match=f'alembic_version was not one of {allowed} before'), \
                            connection.begin_nested():
                        connection.exec_driver_sql(guard)

        for version in (*CHAIN, 'wrong'):
            check([version], version in accepted)
        check([], False)
        # Two rows still fail the single-row check: two allowed ones, or the head and another for a head-only guard.
        check(accepted[:2] if len(accepted) > 1 else (*accepted, 'wrong'), False)
        db.rollback()


def test_score_promotions_guard_accepts_only_its_exact_predecessor(client):
    body, = transactions('score-promotions.sql')
    guard, = re.findall(r'DO \$\$ BEGIN\n.*?END \$\$;', body, re.S)
    with SessionLocal() as db:
        connection = db.connection()
        for versions in ([], *([revision] for revision in CHAIN), ['wrong'], [JUDGE_CHECKPOINTS, 'wrong']):
            connection.execute(text('DELETE FROM alembic_version'))
            for version in versions:
                connection.execute(text('INSERT INTO alembic_version VALUES (:v)'), {'v': version})
            if versions == [JUDGE_CHECKPOINTS]:
                connection.exec_driver_sql(guard)
            else:
                with pytest.raises(DBAPIError, match=f'alembic_version was not {JUDGE_CHECKPOINTS} before'), \
                        connection.begin_nested():
                    connection.exec_driver_sql(guard)
        db.rollback()
