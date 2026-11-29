"""WS10 A3 — append-only score history under concurrency (Postgres).

Two rescores of one session, finalized at the same moment, must serialize on the
``SELECT … FOR UPDATE`` lock of the session row in
``SQLStore.finalize_score_attempt``: no deadlock, both results persist, and
exactly one run ends ``status='completed'`` + ``is_current=true``. Without the
lock the two transactions would both demote/promote and race to an undefined
current (or violate the ``uq_score_runs_current_per_session`` partial index).
"""

from __future__ import annotations

from tests_tenancy_postgres.session_rows import insert_session

from contextlib import contextmanager
import json
import secrets
import threading
import time
from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.repositories.sql_store import ScoreAttemptSupersededError, SQLStore
from tests.helpers import steps_score


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def _seed_session(owner_engine: Engine, tenant_id: str, session_id: str) -> None:
    now = datetime.now(timezone.utc)
    case_id = f"case_{secrets.token_hex(4)}"
    task_family_id = f"tf_{secrets.token_hex(4)}"
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO case_specs (
                    id, tenant_id, title, scenario, artifacts, metrics,
                    allowed_tools, simulator_block_ids, simulator_tool_ids,
                    status, version, assessment_format, datasets, parts,
                    blueprint_summary, blueprint_validation, created_at, updated_at
                ) VALUES (
                    :id, :tenant_id, 'Score Concurrency Seed', 'Seed', '[]'::json, '[]'::json,
                    '[]'::json, '[]'::json, '[]'::json, 'draft', 'v1',
                    'analysis_simulation', '[]'::json, '[]'::json, '{}'::json,
                    '{}'::json, :now, :now
                )
                """
            ),
            {"id": case_id, "tenant_id": tenant_id, "now": now},
        )
        conn.execute(
            text(
                """
                INSERT INTO task_families (
                    id, tenant_id, case_id, variants, rubric_id, status,
                    template_lifecycle_status, version, generation_diagnostics,
                    scoring_config, validity_review, governance_policy
                ) VALUES (
                    :id, :tenant_id, :case_id, '[]'::json, 'rubric_seed', 'published',
                    'active', 1, '{}'::json, '{}'::json, '{}'::json, '{}'::json
                )
                """
            ),
            {"id": task_family_id, "tenant_id": tenant_id, "case_id": case_id},
        )
        insert_session(conn, session_id=session_id, tenant_id=tenant_id,
                       task_family_id=task_family_id, case_id=case_id, now=now, status="submitted")


def _insert_running_run(
    owner_engine: Engine, tenant_id: str, session_id: str, run_id: str, *, job_id: str, job_attempt: int
) -> None:
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO score_runs (
                    id, tenant_id, session_id, scorer_version, rubric_record_id,
                    rubric_version, rubric_owner_tenant_id, status,
                    is_current, created_at, mode, job_id, job_attempt
                ) VALUES (
                    :id, :tenant_id, :session_id, '0.2.0', 'r1', '1.0',
                    :tenant_id, 'running', false, :now, 'live',
                    :job_id, :job_attempt
                )
                """
            ),
            {
                "id": run_id,
                "tenant_id": tenant_id,
                "session_id": session_id,
                "now": datetime.now(timezone.utc),
                "job_id": job_id,
                "job_attempt": job_attempt,
            },
        )


def _insert_job_run(
    owner_engine: Engine, tenant_id: str, job_id: str, session_id: str, *, attempt_count: int
) -> None:
    now = datetime.now(timezone.utc)
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO job_runs (
                    id, tenant_id, created_by, job_type, target_type, target_id,
                    status, request_payload, attempt_count, max_attempts,
                    created_at, updated_at, lease_owner
                ) VALUES (
                    :id, :tenant_id, 'worker', 'score', 'session', :sid,
                    'running', CAST(:payload AS json), :ac, 3, :now, :now, 'worker'
                )
                """
            ),
            {
                "id": job_id,
                "tenant_id": tenant_id,
                "sid": session_id,
                # Real score jobs carry the session id in request_payload —
                # _score_job_session_id (and thus _lock_score_session_for_job)
                # reads it from there, not from target_id.
                "payload": json.dumps({"session_id": session_id}),
                "ac": attempt_count,
                "now": now,
            },
        )


def _finalize(store: SQLStore, tenant_id: str, session_id: str, run_id: str) -> str:
    values = _result_values(store, tenant_id, session_id, run_id)
    store.finalize_score_attempt(
        tenant_id=tenant_id,
        session_id=session_id,
        run_id=run_id,
        result_values=values,
        report_payload={
            "session_id": session_id,
            "score_result": {"id": values["id"], "score_run_id": run_id},
        },
        scorer_version="0.2.0",
        model_id_served=None,
    )
    return values["id"]


def _result_values(store: SQLStore, tenant_id: str, session_id: str, run_id: str) -> dict:
    score = steps_score(UUID(session_id)).model_copy(update={"score_run_id": UUID(run_id)})
    values = store.scores._values_for_write(str(score.id), score.model_dump(mode="json"))
    values["tenant_id"] = tenant_id
    return values


@pytest.mark.parametrize("reader", ["current_score_result", "current_serving_report"])
@pytest.mark.parametrize("rescore", [False, True])
def test_serving_read_keeps_snapshot_when_finalize_commits(owner_engine, reader, rescore):
    tenant = f"tenant_snapshot_{secrets.token_hex(3)}"
    session_id = str(uuid4())
    _seed_session(owner_engine, tenant, session_id)
    writer = SQLStore(tenant_session_factory=sessionmaker(bind=owner_engine))

    def running_run():
        run_id, job_id = str(uuid4()), str(uuid4())
        _insert_job_run(owner_engine, tenant, job_id, session_id, attempt_count=1)
        _insert_running_run(owner_engine, tenant, session_id, run_id, job_id=job_id, job_attempt=1)
        return run_id

    previous_id = _finalize(writer, tenant, session_id, running_run()) if rescore else None
    run_id = running_run()
    finalized = []

    class InterleavingSession(Session):
        def execute(self, *args, **kwargs):
            result = super().execute(*args, **kwargs)
            if not finalized:
                # Commit on a separate connection after the reader's first SELECT.
                finalized.append(_finalize(writer, tenant, session_id, run_id))
            return result

    reader_store = SQLStore(tenant_session_factory=sessionmaker(bind=owner_engine, class_=InterleavingSession))
    payload = getattr(reader_store, reader)(session_id)
    assert len(finalized) == 1
    if previous_id is None:
        assert payload is None  # The pending state consumed by the debrief's 409 path.
    else:
        result = payload["score_result"] if reader == "current_serving_report" else payload
        assert str(result["id"]) == previous_id
    current = getattr(writer, reader)(session_id)
    result = current["score_result"] if reader == "current_serving_report" else current
    assert str(result["id"]) == finalized[0]


@pytest.mark.parametrize("reader", ["current_score_result", "current_serving_report"])
def test_serving_read_does_not_expose_other_tenant_results(owner_engine, runtime_engine, reader):
    from app.repositories.sql_store import ScoreServingIntegrityError

    tenant = f"tenant_serving_{secrets.token_hex(3)}"
    session_id, run_id, job_id = str(uuid4()), str(uuid4()), str(uuid4())
    _seed_session(owner_engine, tenant, session_id)
    _insert_job_run(owner_engine, tenant, job_id, session_id, attempt_count=1)
    _insert_running_run(owner_engine, tenant, session_id, run_id, job_id=job_id, job_attempt=1)
    writer = SQLStore(tenant_session_factory=sessionmaker(bind=owner_engine))
    result_id = _finalize(writer, tenant, session_id, run_id)
    scope = tenant

    @contextmanager
    def scoped_session():
        with Session(runtime_engine) as db:
            db.execute(text("SELECT set_config('app.current_tenant_id', :tenant, true)"), {"tenant": scope})
            yield db

    store = SQLStore(tenant_session_factory=scoped_session)
    payload = getattr(store, reader)(session_id)
    result = payload["score_result"] if reader == "current_serving_report" else payload
    assert str(result["id"]) == result_id
    scope = f"other_{tenant}"
    assert getattr(store, reader)(session_id) is None
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE score_runs SET is_current = false WHERE id = :id"), {"id": run_id})
    assert getattr(store, reader)(session_id) is None
    scope = tenant
    with pytest.raises(ScoreServingIntegrityError, match="no completed current run"):
        getattr(store, reader)(session_id)


def test_concurrent_rescores_serialize_to_one_current(owner_engine: Engine) -> None:
    tenant = f"tenant_score_{secrets.token_hex(3)}"
    session_id = str(uuid4())
    _seed_session(owner_engine, tenant, session_id)

    run_ids = [str(uuid4()) for _ in range(2)]
    for i, run_id in enumerate(run_ids):
        # Each rescore has a distinct owning job; the finalizer fails closed on a
        # missing job (finding R3-1), so the job_runs row must exist.
        _insert_job_run(owner_engine, tenant, f"job_{i}", session_id, attempt_count=1)
        _insert_running_run(
            owner_engine, tenant, session_id, run_id, job_id=f"job_{i}", job_attempt=1
        )

    factory = sessionmaker(bind=owner_engine, future=True)
    store = SQLStore(tenant_session_factory=factory)

    barrier = threading.Barrier(2)
    errors: list[BaseException] = []

    def worker(i: int) -> None:
        values = _result_values(store, tenant, session_id, run_ids[i])
        report_payload = {
            "session_id": session_id,
            "score_result": {"id": values["id"], "score_run_id": run_ids[i]},
        }
        barrier.wait()  # force the two finalizes to contend for the session lock
        try:
            store.finalize_score_attempt(
                tenant_id=tenant,
                session_id=session_id,
                run_id=run_ids[i],
                result_values=values,
                report_payload=report_payload,
                scorer_version="0.2.0",
                model_id_served=None,
            )
        except BaseException as exc:  # Surface any thread failure.
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors, f"finalize(s) failed: {errors}"

    with owner_engine.begin() as conn:
        current = conn.execute(
            text(
                "SELECT count(*) FROM score_runs "
                "WHERE session_id = :s AND is_current = true AND status = 'completed'"
            ),
            {"s": session_id},
        ).scalar()
        completed = conn.execute(
            text("SELECT count(*) FROM score_runs WHERE session_id = :s AND status = 'completed'"),
            {"s": session_id},
        ).scalar()
        results = conn.execute(
            text("SELECT count(*) FROM score_results WHERE session_id = :s"),
            {"s": session_id},
        ).scalar()
        # The report's embedded result id matches the current run's result.
        current_result_id = conn.execute(
            text(
                "SELECT sr.id FROM score_results sr "
                "JOIN score_runs run ON run.tenant_id = sr.tenant_id AND run.id = sr.score_run_id "
                "WHERE sr.session_id = :s AND run.is_current = true AND run.status = 'completed'"
            ),
            {"s": session_id},
        ).scalar()
        report_result_id = conn.execute(
            text("SELECT payload -> 'score_result' ->> 'id' FROM reports WHERE session_id = :s"),
            {"s": session_id},
        ).scalar()

    assert current == 1  # exactly one current run — the lock serialized the flip
    assert completed == 2  # both attempts completed
    assert results == 2  # append-only: two result rows
    assert report_result_id == str(current_result_id)  # report tracks the current result


def test_late_worker_finalize_refused_after_orphan_terminalized(owner_engine: Engine) -> None:
    """Finding 3: a real expired-lease/late-worker race. The reclaim worker
    (attempt 2) completes and becomes current; the late worker's run (attempt 1)
    was terminalized to ``failed`` by the reclaim. When the late worker finally
    tries to finalize, the fence refuses — it cannot resurrect its run as
    completed/current and overwrite the reclaim worker's result."""
    tenant = f"tenant_score_{secrets.token_hex(3)}"
    session_id = str(uuid4())
    _seed_session(owner_engine, tenant, session_id)
    job_id = f"job_{secrets.token_hex(3)}"
    _insert_job_run(owner_engine, tenant, job_id, session_id, attempt_count=2)

    factory = sessionmaker(bind=owner_engine, future=True)
    store = SQLStore(tenant_session_factory=factory)

    # Reclaim worker (attempt 2): finalize a completed current result.
    winner_run = str(uuid4())
    _insert_running_run(owner_engine, tenant, session_id, winner_run, job_id=job_id, job_attempt=2)
    winner_result = _finalize(store, tenant, session_id, winner_run)

    # Late worker's run (attempt 1), terminalized to failed by the reclaim.
    stale_run = str(uuid4())
    _insert_running_run(owner_engine, tenant, session_id, stale_run, job_id=job_id, job_attempt=1)
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE score_runs SET status='failed' WHERE id = :id"), {"id": stale_run})

    stale_values = _result_values(store, tenant, session_id, stale_run)
    with pytest.raises(ScoreAttemptSupersededError):
        store.finalize_score_attempt(
            tenant_id=tenant,
            session_id=session_id,
            run_id=stale_run,
            result_values=stale_values,
            report_payload={
                "session_id": session_id,
                "score_result": {"id": stale_values["id"], "score_run_id": stale_run},
            },
            scorer_version="0.2.0",
            model_id_served=None,
        )

    with owner_engine.begin() as conn:
        current = conn.execute(
            text(
                "SELECT count(*) FROM score_runs "
                "WHERE session_id = :s AND is_current = true AND status = 'completed'"
            ),
            {"s": session_id},
        ).scalar()
        results = conn.execute(
            text("SELECT count(*) FROM score_results WHERE session_id = :s"), {"s": session_id}
        ).scalar()
        current_result_id = conn.execute(
            text("SELECT id FROM score_results WHERE session_id = :s"), {"s": session_id}
        ).scalar()

    assert current == 1  # only the reclaim worker's run is current
    assert results == 1  # the late worker's result was never inserted
    assert current_result_id == winner_result


def test_late_worker_finalize_refused_when_job_attempt_advanced(owner_engine: Engine) -> None:
    """Finding 3: the race where the late worker reaches finalize BEFORE the
    reclaim terminalizes its orphan — the run is still ``running``, so the
    status guard alone would let it through. The job-attempt fence catches it:
    the run's ``job_attempt`` no longer matches the job's advanced attempt."""
    tenant = f"tenant_score_{secrets.token_hex(3)}"
    session_id = str(uuid4())
    _seed_session(owner_engine, tenant, session_id)
    job_id = f"job_{secrets.token_hex(3)}"
    _insert_job_run(owner_engine, tenant, job_id, session_id, attempt_count=1)

    factory = sessionmaker(bind=owner_engine, future=True)
    store = SQLStore(tenant_session_factory=factory)

    stale_run = str(uuid4())
    _insert_running_run(owner_engine, tenant, session_id, stale_run, job_id=job_id, job_attempt=1)

    # Reclaim advances the job's attempt; the late worker's run is still running.
    with owner_engine.begin() as conn:
        conn.execute(text("UPDATE job_runs SET attempt_count = 2 WHERE id = :id"), {"id": job_id})

    stale_values = _result_values(store, tenant, session_id, stale_run)
    with pytest.raises(ScoreAttemptSupersededError):
        store.finalize_score_attempt(
            tenant_id=tenant,
            session_id=session_id,
            run_id=stale_run,
            result_values=stale_values,
            report_payload={
                "session_id": session_id,
                "score_result": {"id": stale_values["id"], "score_run_id": stale_run},
            },
            scorer_version="0.2.0",
            model_id_served=None,
        )

    with owner_engine.begin() as conn:
        results = conn.execute(
            text("SELECT count(*) FROM score_results WHERE session_id = :s"), {"s": session_id}
        ).scalar()
        current = conn.execute(
            text("SELECT count(*) FROM score_runs WHERE session_id = :s AND is_current = true"),
            {"s": session_id},
        ).scalar()
        status = conn.execute(
            text("SELECT status FROM score_runs WHERE id = :id"), {"id": stale_run}
        ).scalar()

    assert results == 0  # nothing persisted
    assert current == 0  # nothing promoted
    assert status == "running"  # the fence refused before promotion; run untouched


def test_finalize_refused_when_owning_job_row_is_missing(owner_engine: Engine) -> None:
    """Finding R3-1 (fail closed on a missing job): a run that names a job whose
    row is gone cannot be verified against the job's current attempt. The old
    fence accepted this (``None`` attempt slipped past the ``is not None`` guard)
    and promoted the unverifiable run. The finalizer must refuse instead."""
    tenant = f"tenant_score_{secrets.token_hex(3)}"
    session_id = str(uuid4())
    _seed_session(owner_engine, tenant, session_id)

    factory = sessionmaker(bind=owner_engine, future=True)
    store = SQLStore(tenant_session_factory=factory)

    run_id = str(uuid4())
    # job_id is set on the run, but NO job_runs row exists for it.
    _insert_running_run(owner_engine, tenant, session_id, run_id, job_id="ghost_job", job_attempt=1)

    values = _result_values(store, tenant, session_id, run_id)
    with pytest.raises(ScoreAttemptSupersededError):
        store.finalize_score_attempt(
            tenant_id=tenant,
            session_id=session_id,
            run_id=run_id,
            result_values=values,
            report_payload={
                "session_id": session_id,
                "score_result": {"id": values["id"], "score_run_id": run_id},
            },
            scorer_version="0.2.0",
            model_id_served=None,
        )

    with owner_engine.begin() as conn:
        results = conn.execute(
            text("SELECT count(*) FROM score_results WHERE session_id = :s"), {"s": session_id}
        ).scalar()
        current = conn.execute(
            text("SELECT count(*) FROM score_runs WHERE session_id = :s AND is_current = true"),
            {"s": session_id},
        ).scalar()
        status = conn.execute(
            text("SELECT status FROM score_runs WHERE id = :id"), {"id": run_id}
        ).scalar()

    assert results == 0  # nothing persisted
    assert current == 0  # nothing promoted
    assert status == "running"  # refused before promotion


def test_barrier_race_reclaim_terminalize_never_overwritten_by_stale_finalize(
    owner_engine: Engine,
) -> None:
    """Finding R3-1: a genuinely concurrent reclaim-vs-finalize race (the prior
    tests drive the two operations sequentially). Two threads hit a barrier: one
    finalizes the run, the other terminalizes it (``running`` -> ``failed``) as a
    lease reclaim would. Promotion is an atomic conditional update fenced on
    ``status='running'``, so the two serialize on the run row. The invariant that
    the old between-check-and-write fence violated: **if the reclaim's terminalize
    took effect, the stale finalize is refused** — it can never overwrite
    ``failed`` with ``completed``/``is_current``. The two outcomes are mutually
    exclusive (exactly one wins), for every interleaving."""
    factory = sessionmaker(bind=owner_engine, future=True)
    store = SQLStore(tenant_session_factory=factory)

    for _ in range(15):
        tenant = f"tenant_race_{secrets.token_hex(3)}"
        session_id = str(uuid4())
        _seed_session(owner_engine, tenant, session_id)
        job_id = f"job_{secrets.token_hex(3)}"
        _insert_job_run(owner_engine, tenant, job_id, session_id, attempt_count=1)
        run_id = str(uuid4())
        _insert_running_run(owner_engine, tenant, session_id, run_id, job_id=job_id, job_attempt=1)

        values = _result_values(store, tenant, session_id, run_id)
        report_payload = {
            "session_id": session_id,
            "score_result": {"id": values["id"], "score_run_id": run_id},
        }

        barrier = threading.Barrier(2)
        outcome: dict[str, object] = {}

        def finalizer() -> None:
            barrier.wait()
            try:
                store.finalize_score_attempt(
                    tenant_id=tenant,
                    session_id=session_id,
                    run_id=run_id,
                    result_values=values,
                    report_payload=report_payload,
                    scorer_version="0.2.0",
                    model_id_served=None,
                )
                outcome["finalize_raised"] = False
            except ScoreAttemptSupersededError:
                outcome["finalize_raised"] = True

        def reclaim() -> None:
            barrier.wait()
            with owner_engine.begin() as conn:
                outcome["terminalize_rowcount"] = conn.execute(
                    text(
                        "UPDATE score_runs SET status='failed' "
                        "WHERE id = :id AND status = 'running'"
                    ),
                    {"id": run_id},
                ).rowcount

        threads = [threading.Thread(target=finalizer), threading.Thread(target=reclaim)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        with owner_engine.begin() as conn:
            run_status, is_current = conn.execute(
                text("SELECT status, is_current FROM score_runs WHERE id = :id"), {"id": run_id}
            ).one()
            results = conn.execute(
                text("SELECT count(*) FROM score_results WHERE session_id = :s"), {"s": session_id}
            ).scalar()

        terminalized = outcome["terminalize_rowcount"] == 1
        finalize_won = outcome["finalize_raised"] is False

        # Exactly one of {reclaim terminalize, finalize promote} won the run row.
        assert terminalized != finalize_won, (
            f"both or neither won: terminalized={terminalized} finalize_won={finalize_won}"
        )
        if terminalized:
            # The reclaim won: the stale finalize was fenced — no overwrite.
            assert run_status == "failed"
            assert results == 0
        else:
            # The finalize won: promoted with its result row; reclaim no-op'd.
            assert run_status == "completed"
            assert is_current is True
            assert results == 1


def test_finalize_refused_when_job_attempt_advances_concurrently(owner_engine: Engine) -> None:
    """Finding R4-1: the attempt fence must survive READ COMMITTED. An EXISTS
    check in the promote reads ``job_runs.attempt_count`` at the promote
    statement's own snapshot, so a reclaim committing the next attempt
    concurrently can be missed and the stale run promoted; the reclaim's later
    terminalize then no-ops against the now-``completed`` run. finalize must
    instead lock the owning job row (``SELECT … FOR UPDATE``) and validate the
    attempt under that lock, so a concurrent attempt-advance serializes and
    finalize refuses.

    Deterministic race: the advancer opens a transaction and updates the job's
    attempt, holding the row lock uncommitted; finalize then runs. With the lock
    finalize blocks on the job row until the advancer commits, then reads the
    advanced attempt and refuses. Without the lock (EXISTS-only, a plain MVCC
    read) finalize reads the still-committed old attempt and wrongly promotes."""
    tenant = f"tenant_adv_{secrets.token_hex(3)}"
    session_id = str(uuid4())
    _seed_session(owner_engine, tenant, session_id)
    job_id = f"job_{secrets.token_hex(3)}"
    _insert_job_run(owner_engine, tenant, job_id, session_id, attempt_count=1)
    run_id = str(uuid4())
    _insert_running_run(owner_engine, tenant, session_id, run_id, job_id=job_id, job_attempt=1)

    # The finalizer runs on a dedicated engine with a unique application_name so
    # the pg_stat_activity poll below matches ONLY its backend — a database-wide
    # wait_event poll can false-pass on a parallel test's unrelated lock wait.
    finalizer_app_name = f"a3-finalize-race-{secrets.token_hex(4)}"
    finalize_engine = create_engine(
        owner_engine.url, connect_args={"application_name": finalizer_app_name}, future=True
    )
    factory = sessionmaker(bind=finalize_engine, future=True)
    store = SQLStore(tenant_session_factory=factory)
    values = _result_values(store, tenant, session_id, run_id)
    report_payload = {
        "session_id": session_id,
        "score_result": {"id": values["id"], "score_run_id": run_id},
    }

    lock_held = threading.Event()
    release = threading.Event()
    outcome: dict[str, object] = {}

    def advancer() -> None:
        with owner_engine.begin() as conn:
            conn.execute(
                text("UPDATE job_runs SET attempt_count = 2 WHERE id = :j"), {"j": job_id}
            )
            lock_held.set()
            release.wait(timeout=10)
        # the transaction commits on context exit, releasing the row lock

    def finalizer() -> None:
        lock_held.wait(timeout=10)  # the advancer holds the job-row lock first
        try:
            store.finalize_score_attempt(
                tenant_id=tenant,
                session_id=session_id,
                run_id=run_id,
                result_values=values,
                report_payload=report_payload,
                scorer_version="0.2.0",
                model_id_served=None,
            )
            outcome["raised"] = False
        except ScoreAttemptSupersededError:
            outcome["raised"] = True

    ta = threading.Thread(target=advancer)
    tb = threading.Thread(target=finalizer)
    ta.start()
    tb.start()

    # Synchronize on the finalizer actually blocking on the job-row lock, not a
    # wall-clock guess — a liveness check (thread still alive after N seconds)
    # can false-pass on scheduler delay. Poll pg_stat_activity until a backend is
    # actively waiting on a Lock (the advancer is parked on a Python event, idle-
    # in-transaction, so it does not match), then release the holder.
    def _finalizer_blocked_on_lock() -> bool:
        with owner_engine.connect() as conn:
            return bool(
                conn.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND state = 'active' "
                        "AND wait_event_type = 'Lock' "
                        "AND application_name = :app"
                    ),
                    {"app": finalizer_app_name},
                ).scalar()
            )

    deadline = time.time() + 15.0
    blocked = False
    while time.time() < deadline:
        if _finalizer_blocked_on_lock():
            blocked = True
            break
        time.sleep(0.05)
    release.set()  # advancer commits attempt=2, releasing the lock
    ta.join(timeout=10)
    tb.join(timeout=10)
    assert not ta.is_alive() and not tb.is_alive()  # bounded joins actually completed
    finalize_engine.dispose()

    assert blocked is True  # THIS finalizer's backend provably waited on the job-row lock
    assert outcome.get("raised") is True  # then saw the advanced attempt and refused

    with owner_engine.begin() as conn:
        status = conn.execute(
            text("SELECT status FROM score_runs WHERE id = :id"), {"id": run_id}
        ).scalar()
        results = conn.execute(
            text("SELECT count(*) FROM score_results WHERE session_id = :s"), {"s": session_id}
        ).scalar()
    assert status == "running"  # the stale run was not promoted
    assert results == 0


def test_finalize_and_failure_path_take_locks_in_the_same_order(owner_engine: Engine) -> None:
    """Finding R5-1: global lock order is SESSION before JOB. finalize locks the
    session row then the owning job row; the permanent-score-failure path clears
    the session's pending scoring input, so it must also lock session-before-job.
    If the two paths lock in opposite orders PostgreSQL deadlocks. Two threads
    contend on the same session + job rows at a barrier, many iterations: with a
    consistent order they serialize; an inverted failure path deadlocks (one txn
    aborted with a DeadlockDetected ``OperationalError``)."""
    from sqlalchemy.exc import OperationalError

    from app.models.jobs import JobRunModel
    from app.services.jobs import _worker_still_owns_job
    from app.services.score_job_lifecycle import _lock_score_session_for_job

    tenant = f"tenant_lock_{secrets.token_hex(3)}"
    session_id = str(uuid4())
    _seed_session(owner_engine, tenant, session_id)
    job_id = f"job_{secrets.token_hex(3)}"
    _insert_job_run(owner_engine, tenant, job_id, session_id, attempt_count=1)
    run_id = str(uuid4())
    _insert_running_run(owner_engine, tenant, session_id, run_id, job_id=job_id, job_attempt=1)

    factory = sessionmaker(bind=owner_engine, future=True)
    errors: list[BaseException] = []

    def finalize_order() -> None:
        # finalize_score_attempt's lock order: session row, then owning job row.
        with owner_engine.begin() as conn:
            conn.execute(
                text("SELECT id FROM sessions WHERE id = :s FOR UPDATE"), {"s": session_id}
            ).scalar()
            conn.execute(
                text("SELECT id FROM job_runs WHERE id = :j FOR UPDATE"), {"j": job_id}
            ).scalar()

    def failure_path_order() -> None:
        # The REAL permanent-score-failure lock sequence (finding R6: use the
        # production helpers, so a regression in their order turns this red):
        # session row via _lock_score_session_for_job FIRST, then the job row via
        # _worker_still_owns_job, as the except block in process_jobs_once does.
        # (finalize_order above stays a documented mirror: finalize's own
        # session→job order is exercised for real by the serialization and
        # attempt-advance tests in this file.)
        with factory() as db:
            job = db.get(JobRunModel, job_id)
            assert job is not None
            locked_session = _lock_score_session_for_job(db, job)
            assert locked_session == session_id
            assert _worker_still_owns_job(db, job_id=job_id, worker_id="worker", claimed_attempt=1)
            db.commit()

    for _ in range(8):
        barrier = threading.Barrier(2)

        def a() -> None:
            barrier.wait()
            try:
                finalize_order()
            except BaseException as exc:
                errors.append(exc)

        def b() -> None:
            barrier.wait()
            try:
                failure_path_order()
            except BaseException as exc:
                errors.append(exc)

        threads = [threading.Thread(target=a), threading.Thread(target=b)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        assert not any(thread.is_alive() for thread in threads), "lock-order threads hung"

    deadlocks = [e for e in errors if isinstance(e, OperationalError) and "deadlock" in str(e).lower()]
    assert not deadlocks, f"lock-order inversion deadlocked: {deadlocks}"
    assert not errors, f"unexpected errors: {errors}"
