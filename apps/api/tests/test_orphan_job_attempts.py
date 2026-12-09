"""orphan-job-attempts.sql closes running attempts of finished jobs only, prints counts only, and blocks no claim."""
from datetime import timedelta
import json
import re
from threading import Thread
import time
from uuid import uuid4

from alembic import command
import psycopg
import pytest
from tests.job_rollout_fixtures import revision_refusal
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from rubric_backfill_fixtures import Seed, digests, notices, plane
from scripts.apply_schema_one_shot import ONE_SHOTS_DIR, apply_schema_one_shot

__all__ = ["plane"]
FILE = "orphan-job-attempts.sql"
SECRET = "orphan-secret"
P = "orphan-job-attempts: "
ACCEPTED = ("20261110_0003_assignment_modes", "20261111_0001_judge_checkpoints",
            "20261115_0001_score_promotions", "20261113_0001_call_metrics", "20261202_0001_query_indexes")
CLOSED = ("interrupted", "lease_expired")
AFTER = P + "after: running attempts on completed or failed_permanent jobs {} in the {} registered tenants"
ATTEMPTS = text("SELECT id, status, error_code, error_detail, started_at, completed_at FROM job_attempts ORDER BY id")


class JobSeed(Seed):
    def job(self, tenant, status, attempts):
        """A job whose attempt_count is its last attempt number, with one attempt row per status in ``attempts``."""
        job_id = self._id()
        self.conn.execute(text("""INSERT INTO job_runs (id, tenant_id, created_by, job_type, target_type, target_id,
            status, request_payload, result_payload, error_detail, attempt_count, max_attempts, created_at, updated_at)
            VALUES (:id, :tenant, :secret, 'generate', 'session', :secret, :status, CAST(:payload AS json),
            CAST(:payload AS json), :detail, :count, 3, :now, :now)"""),
            {"id": job_id, "tenant": tenant, "status": status, "count": len(attempts), "secret": SECRET, "detail": SECRET,
             "payload": json.dumps({"text": SECRET}), "now": self.now})
        ids = []
        for number, attempt in enumerate(attempts, 1):
            ids.append(self._id())
            self.conn.execute(text("""INSERT INTO job_attempts (id, tenant_id, job_id, attempt_no, status, error_detail,
                started_at) VALUES (:id, :tenant, :job, :number, :status, :secret, :at)"""),
                {"id": ids[-1], "tenant": tenant, "job": job_id, "number": number, "status": attempt,
                 "secret": SECRET, "at": self.now - timedelta(hours=1)})
        return job_id, ids


def _attempts(plane) -> dict[str, tuple]:
    with plane.engine.connect() as conn:
        return {row[0]: tuple(row[1:]) for row in conn.execute(ATTEMPTS)}


def _seed(conn) -> tuple[list[str], list[str]]:
    """Returns the attempt ids that the one-shot closes, and every seeded id."""
    seed = JobSeed(conn)
    seed.org("tenant_a"), seed.public_profile("tenant_c")
    j1, a1 = seed.job("tenant_a", "completed", ["running", "completed"])
    j2, a2 = seed.job("tenant_a", "failed_permanent", ["running", "running", "failed"])
    j3, a3 = seed.job("tenant_a", "pending", ["running"])
    j4, a4 = seed.job("tenant_a", "running", ["interrupted", "running"])
    # A running attempt numbered at the job's attempt_count: an older requeue reset the counter.
    j5, a5 = seed.job("tenant_c", "completed", ["running"])
    j6, a6 = seed.job("tenant_c", "retrying", ["failed", "running"])
    # tenant_d has jobs only, so only job_dispatch_summary names it.
    j7, a7 = seed.job("tenant_d", "failed_permanent", ["running", "failed"])
    j8, a8 = seed.job("tenant_d", "completed", ["completed"])
    closed = [a1[0], a2[0], a2[1], a5[0], a7[0]]
    return closed, [j1, j2, j3, j4, j5, j6, j7, j8, *a1, *a2, *a3, *a4, *a5, *a6, *a7, *a8]


@pytest.mark.parametrize("revision", ACCEPTED)
def test_closes_running_attempts_of_finished_jobs_and_a_second_run_changes_nothing(capsys, plane, revision):
    command.upgrade(plane.cfg, revision)
    with plane.engine.begin() as conn:
        closed, ids = _seed(conn)
    before, attempts_before = digests(plane), _attempts(plane)
    with plane.engine.connect() as conn:
        test_start = conn.scalar(text("SELECT now()"))

    lines = notices(capsys, plane, FILE)

    assert lines == [
        P + "before: running attempts by job status: completed 2, failed_permanent 3, pending 1, retrying 1, "
            "running 1; other 0",
        P + "running -> interrupted (error_code lease_expired): 5 attempts on 4 jobs; job completed 2, "
            "job failed_permanent 3; below the job attempt_count 4, at or above it 1",
        AFTER.format(0, 3),
    ]
    assert not [line for line in lines if SECRET in line or any(seeded in line for seeded in ids)]
    after, attempts_after = digests(plane), _attempts(plane)
    assert {table for table in before if before[table] != after[table]} == {"job_attempts"}
    repair_times = set()
    for attempt_id, (status, error_code, detail, started, completed) in attempts_before.items():
        if attempt_id in closed:
            assert status == "running" and completed is None
            new_status, new_code, new_detail, new_started, new_completed = attempts_after[attempt_id]
            assert (new_status, new_code, new_detail, new_started) == (*CLOSED, detail, started)
            repair_times.add(new_completed)
        else:
            assert attempts_after[attempt_id] == (status, error_code, detail, started, completed)
    # completed_at is the repair time: one shared timestamp, not before the test started.
    assert len(repair_times) == 1 and min(repair_times) >= test_start

    assert notices(capsys, plane, FILE) == [
        P + "before: running attempts by job status: completed 0, failed_permanent 0, pending 1, retrying 1, "
            "running 1; other 0",
        P + "running -> interrupted (error_code lease_expired): 0 attempts on 0 jobs; job completed 0, "
            "job failed_permanent 0; below the job attempt_count 0, at or above it 0",
        AFTER.format(0, 3) + "; nothing to change",
    ]
    assert digests(plane) == after


def test_refuses_a_running_attempt_of_a_job_with_an_unknown_status_and_changes_nothing(capsys, plane):
    command.upgrade(plane.cfg, ACCEPTED[-1])
    with plane.engine.begin() as conn:
        seed = JobSeed(conn)
        seed.org("tenant_a")
        seed.job("tenant_a", "completed", ["running", "completed"])
        seed.job("tenant_a", "cancelled", ["running"])
    before = digests(plane)
    capsys.readouterr()

    with pytest.raises(psycopg.Error) as raised:
        notices(capsys, plane, FILE)

    assert raised.value.diag.message_primary == (
        P + "1 running attempts belong to jobs with a status outside completed, failed_permanent, pending, retrying, "
        "running; nothing changed")
    assert P + "before: running attempts by job status: completed 1, failed_permanent 0, pending 0, retrying 0, " \
        "running 0; other 1" in capsys.readouterr().out
    assert digests(plane) == before


def test_refuses_another_version_and_prints_no_notice(capsys, plane):
    capsys.readouterr()
    with pytest.raises(psycopg.Error, match=revision_refusal(ACCEPTED)):
        notices(capsys, plane, FILE)
    assert "NOTICE" not in capsys.readouterr().out


def test_held_locks_block_no_claim_and_hold_a_re_pend_of_a_locked_job(plane):
    """After the one-shot body, before COMMIT, a claim's statements (services/job_claim.py claim_job) do not wait."""
    command.upgrade(plane.cfg, "head")
    with plane.engine.begin() as conn:
        seed = JobSeed(conn)
        seed.org("tenant_a")
        finished, _ = seed.job("tenant_a", "completed", ["running", "completed"])
        expired, expired_attempts = seed.job("tenant_a", "running", ["running"])
        pending, _ = seed.job("tenant_a", "pending", [])
    body = (ONE_SHOTS_DIR / FILE).read_text().split("BEGIN;\n", 1)[1].rsplit("COMMIT;", 1)[0]
    with plane.engine.connect() as one_shot, one_shot.begin() as held:
        one_shot.exec_driver_sql(body)
        with plane.engine.connect() as worker:
            with worker.begin():
                worker.exec_driver_sql("SET LOCAL lock_timeout = '1s'")
                for job_id in (expired, pending):
                    claimed = worker.execute(text("SELECT id FROM job_runs WHERE id = :id AND status IN "
                                                  "('pending', 'running') FOR UPDATE SKIP LOCKED"), {"id": job_id})
                    assert claimed.scalar() == job_id
                    worker.execute(text("UPDATE job_runs SET status = 'running', attempt_count = attempt_count + 1, "
                                        "lease_owner = 'w' WHERE id = :id"), {"id": job_id})
                    worker.execute(text("UPDATE job_attempts SET status = 'interrupted', error_code = 'lease_expired' "
                                        "WHERE job_id = :id AND status = 'running'"), {"id": job_id})
                    worker.execute(text("INSERT INTO job_attempts (id, tenant_id, job_id, attempt_no, status, started_at) "
                                        "SELECT :attempt, tenant_id, id, attempt_count, 'running', now() FROM job_runs "
                                        "WHERE id = :id"), {"attempt": str(uuid4()), "id": job_id})
            with pytest.raises(OperationalError, match="lock timeout"), worker.begin():
                worker.exec_driver_sql("SET LOCAL lock_timeout = '1s'")
                worker.execute(text("UPDATE job_runs SET status = 'pending' WHERE id = :id"), {"id": finished})
        held.rollback()
    with plane.engine.connect() as conn:
        assert conn.scalar(text("SELECT status FROM job_attempts WHERE id = :id"),
                           {"id": expired_attempts[0]}) == "interrupted"


def test_the_file_sets_its_lock_and_statement_timeouts():
    head = (ONE_SHOTS_DIR / FILE).read_text().split("DO $$", 1)[0]
    assert "BEGIN;\nSET LOCAL lock_timeout = '5s';\nSET LOCAL statement_timeout = '60s';\n" in head


def _wait_until_blocked_by(plane, holder_pid: int, one_shot: Thread, errors: list[BaseException]) -> None:
    """Return once a backend waits on a lock that ``holder_pid`` holds; fail if the one-shot ends first."""
    deadline = time.monotonic() + 60
    # Autocommit: PostgreSQL keeps one pg_stat_activity snapshot for a whole transaction, so a poll in one
    # transaction never sees a one-shot backend that connects after the first poll.
    with plane.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        while time.monotonic() < deadline:
            if conn.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"),
                           {"pid": holder_pid}):
                return
            if not one_shot.is_alive():
                raise AssertionError(f"the one-shot ended before it waited on the held lock: {errors!r}")
            time.sleep(0.02)
    raise AssertionError("the one-shot did not wait on the held lock within 60 s")


def test_a_job_that_ends_after_the_lock_statement_waits_for_a_second_run(capsys, plane):
    command.upgrade(plane.cfg, ACCEPTED[-1])
    with plane.engine.begin() as conn:
        seed = JobSeed(conn)
        seed.org("tenant_a")
        held_job, held_attempts = seed.job("tenant_a", "completed", ["running", "completed"])
        late_job, late_attempts = seed.job("tenant_a", "running", ["running", "running"])
    errors: list[BaseException] = []

    def run() -> None:
        try:
            apply_schema_one_shot(database_url=plane.url, filename=FILE)
        except BaseException as exc:  # Re-raised in the test thread below.
            errors.append(exc)

    capsys.readouterr()
    with plane.engine.connect() as holder:
        holder.begin()
        holder.execute(text("SELECT id FROM job_runs WHERE id = :id FOR UPDATE"), {"id": held_job})
        holder_pid = holder.scalar(text("SELECT pg_backend_pid()"))
        one_shot = Thread(target=run)
        one_shot.start()
        # The lock statement waits on held_job; late_job ends before the statement returns, so it is not locked.
        _wait_until_blocked_by(plane, holder_pid, one_shot, errors)
        with plane.engine.begin() as worker:
            worker.execute(text("UPDATE job_runs SET status = 'completed' WHERE id = :id"), {"id": late_job})
            worker.execute(text("UPDATE job_attempts SET status = 'completed' WHERE id = :id"), {"id": late_attempts[1]})
        holder.rollback()
        one_shot.join(60)
    assert not one_shot.is_alive() and not errors
    lines = [line.removeprefix("schema-one-shot: NOTICE ") for line in capsys.readouterr().out.splitlines()
             if line.startswith("schema-one-shot: NOTICE ")]
    assert lines == [
        P + "before: running attempts by job status: completed 2, failed_permanent 0, pending 0, retrying 0, "
            "running 0; other 0",
        P + "running -> interrupted (error_code lease_expired): 1 attempts on 1 jobs; job completed 1, "
            "job failed_permanent 0; below the job attempt_count 1, at or above it 0",
        AFTER.format(1, 1),
    ]
    with plane.engine.connect() as conn:
        assert conn.scalar(text("SELECT status FROM job_attempts WHERE id = :id"), {"id": late_attempts[0]}) == "running"
        assert conn.scalar(text("SELECT status FROM job_attempts WHERE id = :id"), {"id": held_attempts[0]}) == CLOSED[0]

    assert notices(capsys, plane, FILE)[1:] == [
        P + "running -> interrupted (error_code lease_expired): 1 attempts on 1 jobs; job completed 1, "
            "job failed_permanent 0; below the job attempt_count 1, at or above it 0",
        AFTER.format(0, 1),
    ]


def test_every_handler_branch_but_the_own_refusal_raises_the_fixed_line():
    sql = (ONE_SHOTS_DIR / FILE).read_text()
    assert not [word for word in ("SQLERRM", "PG_EXCEPTION_DETAIL", "PG_EXCEPTION_CONTEXT", "GET STACKED DIAGNOSTICS")
                if word in sql]
    handlers = re.findall(r"\nEXCEPTION\n(.*?)\nEND \$\$;", sql, re.S)
    assert len(handlers) == sql.count("DO $$") == 2
    fixed = re.compile(r"RAISE EXCEPTION USING ERRCODE = (?:'(\w{5})'|SQLSTATE), MESSAGE = 'orphan-job-attempts: "
                       r"failed: SQLSTATE (?:\1 \w+|' \|\| SQLSTATE\s+\|\| ' other); nothing changed';")
    for handler in handlers:
        branches = re.split(r"\n {4}WHEN ", handler)[1:]
        assert [branch.split(" THEN", 1)[0] for branch in branches] == [
            "SQLSTATE 'OJA01'", "lock_not_available", "query_canceled", "deadlock_detected", "OTHERS"]
        assert branches[0].split(" THEN", 1)[1].strip() == "RAISE;"
        for branch in branches[1:]:
            assert fixed.fullmatch(branch.split(" THEN", 1)[1].strip()), branch


@pytest.mark.parametrize("timeouts,hold,line", [
    (("1s", "60s"), "job", "SQLSTATE 55P03 lock_not_available"),
    (("30s", "1s"), "job", "SQLSTATE 57014 query_canceled"),
    (("1s", "60s"), "alembic_version", "SQLSTATE 55P03 lock_not_available"),
])
def test_a_timeout_prints_one_fixed_line_with_no_row_location_statement_or_value(
        capsys, plane, tmp_path, timeouts, hold, line):
    # A copy with shorter timeouts; the reviewed file keeps 5 s and 60 s.
    sql = (ONE_SHOTS_DIR / FILE).read_text()
    sql = sql.replace("lock_timeout = '5s'", f"lock_timeout = '{timeouts[0]}'", 1)
    (tmp_path / FILE).write_text(sql.replace("statement_timeout = '60s'", f"statement_timeout = '{timeouts[1]}'", 1))
    command.upgrade(plane.cfg, "head")
    with plane.engine.begin() as conn:
        seed = JobSeed(conn)
        seed.org("tenant_a")
        held_job, held_attempts = seed.job("tenant_a", "completed", ["running", "completed"])
    before = digests(plane)
    capsys.readouterr()
    with plane.engine.connect() as holder:
        holder.begin()
        if hold == "job":
            holder.execute(text("SELECT id FROM job_runs WHERE id = :id FOR UPDATE"), {"id": held_job})
        else:
            # The version guard is the first statement that waits.
            holder.execute(text("LOCK TABLE alembic_version IN ACCESS EXCLUSIVE MODE"))
        with pytest.raises(psycopg.Error) as raised:
            apply_schema_one_shot(database_url=plane.url, filename=FILE, one_shots_dir=tmp_path)
        holder.rollback()

    error = raised.value
    assert error.diag.message_primary == P + f"failed: {line}; nothing changed"
    assert re.fullmatch(r"PL/pgSQL function inline_code_block line \d+ at RAISE", error.diag.context)
    assert str(error) == f"{error.diag.message_primary}\nCONTEXT:  {error.diag.context}"
    assert error.diag.message_detail is None and error.diag.message_hint is None
    output = capsys.readouterr()
    # Both waits come before the first NOTICE.
    assert output.out == output.err == ""
    # The runner prints str(exc) after "schema-one-shot: FAIL (".
    shown = " ".join(str(part) for part in (error, error.diag.message_detail, error.diag.context,
                                             error.diag.message_hint, output.out, output.err))
    assert not re.search(r"\(\d+,\d+\)", shown)
    assert not [word for word in ("job_runs", "job_attempts", "FOR SHARE", "SELECT", SECRET, held_job, *held_attempts)
                if word in shown]
    assert digests(plane) == before
