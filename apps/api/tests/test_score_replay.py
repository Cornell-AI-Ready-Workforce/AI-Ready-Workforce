"""WS10 A3 + A4 — append-only score history and request fingerprints.

A3 (Part A acceptance criterion 5): two runs on one session yield two result
rows keyed by distinct ``score_run_id``s with recorded stream positions;
``is_current`` flips atomically with result persistence; a failed attempt is
recorded without displacing the last successful current result.

A4 (Part A acceptance criterion 6): the full request fingerprint is deterministic and
``llm_call_records`` persists the gateway metadata. The replay mode and the replay
provider retired with the legacy and moves_v1 scorers.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from helpers import (
    ensure_job_run,
    ensure_session,
    steps_score,
)
from app.db.session import SessionLocal
from app.models.entities import ScoreResultModel, ScoreRunModel
from app.models.sessions import SessionModel
from app.repositories.sql_store import ScoreAttemptSupersededError, ScoreServingIntegrityError
from app.schemas.contracts import Interpretation, Report, ScoreResult
from app.repositories.runtime import scoring_repository
from app.services.score_run import (
    RubricProvenance,
    complete_score_run,
    get_current_score_run,
    record_score_run,
    terminalize_orphan_score_runs,
)
from app.repositories.store import store
from sqlalchemy import select


def _rubric() -> RubricProvenance:
    return RubricProvenance(
        rubric_record_id="r1",
        version="1.0",
        owner_tenant_id=None,
    )


def _score_result(session_id, *, score_run_id=None, overall=0.7) -> ScoreResult:
    """A steps_v1 result whose four levels give ``overall`` (a multiple of 0.05 from 0.2 to 1.0)."""
    base, extra = divmod(round(overall * 20), 4)
    levels = {key: base + (index < extra) for index, key in enumerate(("delegation", "description", "discernment", "diligence"))}
    return steps_score(session_id, levels=levels).model_copy(update={"score_run_id": score_run_id})


def _seed_submitted_session(session_id) -> None:
    # Seed the case_spec -> task_family -> session FK chain (SQLite now enforces
    # FKs — WS10 A3 finding P2) so directly-inserted runs/results resolve.
    ensure_session(session_id, tenant_id="tenant_a", status="submitted")


def _run_completed_attempt(session_id, *, overall, position) -> ScoreResult:
    """Record running → save linked result → complete, as the job does."""
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
        input_stream_position=position,
        mode="live",
    )
    result = _score_result(session_id, score_run_id=UUID(run["id"]), overall=overall)
    scoring_repository.save_score(result)
    complete_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        run_id=run["id"],
        status="completed",
        model_id_served="model-x",
    )
    return result


def _finalize_via_store(store, session_id, run_id, *, overall) -> ScoreResult:
    """Finalize the result and report in one PostgreSQL transaction."""
    result = _score_result(session_id, score_run_id=UUID(run_id), overall=overall)
    values = store.scores._values_for_write(str(result.id), result.model_dump(mode="json"))
    values["tenant_id"] = "tenant_a"
    report = Report(
        session_id=session_id,
        score_result=result,
        interpretation=Interpretation(summary=f"summary-{overall}"),
    )
    report_payload = report.model_dump(mode="json")
    store.finalize_score_attempt(
        tenant_id="tenant_a",
        session_id=str(session_id),
        run_id=run_id,
        result_values=values,
        report_payload=report_payload,
        scorer_version="0.2.0",
        model_id_served=None,
    )
    return result


def _result_rows(session_id) -> list[ScoreResultModel]:
    with SessionLocal() as db:
        return list(
            db.execute(
                select(ScoreResultModel).where(ScoreResultModel.session_id == str(session_id))
            )
            .scalars()
            .all()
        )


def _run_rows(session_id) -> list[ScoreRunModel]:
    with SessionLocal() as db:
        return list(
            db.execute(
                select(ScoreRunModel).where(ScoreRunModel.session_id == str(session_id))
            )
            .scalars()
            .all()
        )


def test_two_runs_yield_two_result_rows_keyed_by_distinct_run_ids(client) -> None:
    session_id = uuid4()
    _seed_submitted_session(session_id)

    first = _run_completed_attempt(session_id, overall=0.60, position=3)
    second = _run_completed_attempt(session_id, overall=0.90, position=5)

    rows = _result_rows(session_id)
    assert len(rows) == 2
    run_ids = {row.score_run_id for row in rows}
    assert None not in run_ids
    assert len(run_ids) == 2
    assert {first.id, second.id} == {UUID(row.id) for row in rows}

    runs = {run.id: run for run in _run_rows(session_id)}
    assert {run.input_stream_position for run in runs.values()} == {3, 5}
    assert all(run.mode == "live" for run in runs.values())


def test_is_current_flips_atomically_with_result_persistence(client) -> None:
    session_id = uuid4()
    _seed_submitted_session(session_id)

    _run_completed_attempt(session_id, overall=0.60, position=3)
    second = _run_completed_attempt(session_id, overall=0.90, position=5)

    # The serving result is the one whose run is is_current=True — the latest.
    served = scoring_repository.get_score(session_id)
    assert served is not None
    assert served.id == second.id
    assert served.overall_score == 0.90

    current_run = get_current_score_run(tenant_id="tenant_a", session_id=str(session_id))
    assert current_run is not None
    assert current_run["id"] == str(second.score_run_id)

    runs = _run_rows(session_id)
    assert sum(1 for run in runs if run.is_current) == 1


def test_attempt_two_rescore_atomically_replaces_dimensions_and_overall(
    client,
) -> None:
    session_id = uuid4()
    _seed_submitted_session(session_id)
    store = scoring_repository._store

    def finalize_attempt(*, overall_score: float) -> ScoreResult:
        run = record_score_run(
            tenant_id="tenant_a",
            session_id=str(session_id),
            scorer_version="0.4.0",
            rubric=_rubric(),
            status="running",
            is_current=False,
        )
        result = _score_result(session_id, score_run_id=UUID(run["id"]), overall=overall_score)
        values = store.scores._values_for_write(
            str(result.id),
            result.model_dump(mode="json"),
        )
        values["tenant_id"] = "tenant_a"
        report = Report(
            session_id=session_id,
            score_result=result,
            interpretation=Interpretation(summary=f"summary-{overall_score}"),
        )
        store.finalize_score_attempt(
            tenant_id="tenant_a",
            session_id=str(session_id),
            run_id=run["id"],
            result_values=values,
            report_payload=report.model_dump(mode="json"),
            scorer_version="0.4.0",
            model_id_served=None,
        )
        return result

    first = finalize_attempt(overall_score=0.6)
    second = finalize_attempt(overall_score=0.8)

    served_score = scoring_repository.get_score(session_id)
    served_report = scoring_repository.get_report(session_id)
    assert served_score is not None
    assert served_report is not None
    assert served_score.id == second.id
    assert served_score.overall_score == pytest.approx(0.8)
    assert served_score.dimension_scores == second.dimension_scores != first.dimension_scores
    assert served_report.score_result.id == served_score.id
    assert served_report.score_result.overall_score == served_score.overall_score
    assert served_report.score_result.dimension_scores == served_score.dimension_scores
    assert sum(1 for run in _run_rows(session_id) if run.is_current) == 1


def test_finalize_score_attempt_rejects_void_session_before_writing_result(
    client,
) -> None:
    session_id = uuid4()
    _seed_submitted_session(session_id)
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
        mode="live",
    )
    with SessionLocal() as db:
        session_row = db.get(SessionModel, str(session_id))
        assert session_row is not None
        session_row.status = "void"
        db.commit()

    with pytest.raises(ScoreAttemptSupersededError, match="session is void"):
        _finalize_via_store(store, session_id, run["id"], overall=0.8)

    assert _result_rows(session_id) == []
    assert scoring_repository.get_report(session_id) is None


def test_failed_attempt_does_not_displace_current_result(client) -> None:
    session_id = uuid4()
    _seed_submitted_session(session_id)

    good = _run_completed_attempt(session_id, overall=0.75, position=4)

    # A second attempt starts (running) then fails before persisting a result.
    failed_run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
        input_stream_position=6,
        mode="live",
    )
    complete_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        run_id=failed_run["id"],
        status="failed",
    )

    # Only the successful result exists and it is still served.
    rows = _result_rows(session_id)
    assert len(rows) == 1
    assert UUID(rows[0].id) == good.id

    served = scoring_repository.get_score(session_id)
    assert served is not None
    assert served.id == good.id

    runs = {run.id: run for run in _run_rows(session_id)}
    assert runs[failed_run["id"]].status == "failed"
    assert runs[failed_run["id"]].is_current is False
    assert sum(1 for run in runs.values() if run.is_current) == 1


def test_serving_raises_when_result_has_no_completed_current_run(client) -> None:
    """Rule 6: a result with no completed+current run surfaces an explicit
    integrity error — never a silent latest-by-scored_at fallback (finding 4d)."""
    session_id = uuid4()
    _seed_submitted_session(session_id)
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    # A result linked to a still-running run — no completed current run exists.
    scoring_repository.save_score(_score_result(session_id, score_run_id=UUID(run["id"])))

    with pytest.raises(ScoreServingIntegrityError):
        scoring_repository.get_score(session_id)


def test_sqlite_enforces_score_result_run_fk(client) -> None:
    """Finding P2: the composite result->run FK is enforced on SQLite, not just
    declared. Committing a result with a nonexistent score_run_id raises instead
    of silently persisting a dangling reference."""
    from sqlalchemy.exc import IntegrityError
    from app.models.entities import ScoreResultModel

    store = scoring_repository._store
    session_id = uuid4()
    _seed_submitted_session(session_id)
    result = _score_result(session_id, score_run_id=uuid4())  # run does not exist
    values = store.scores._values_for_write(str(result.id), result.model_dump(mode="json"))
    values["tenant_id"] = "tenant_a"

    with pytest.raises(IntegrityError):
        with SessionLocal() as db:
            db.add(ScoreResultModel(**values))
            db.commit()


def test_get_report_raises_when_result_has_no_completed_current_run(client) -> None:
    """Finding 4: get_report must not bypass the completed+current join. When a
    report row exists but no result maps to a completed current run, serving it
    would hand employer models / exports / dashboards a stale or corrupt report
    even though get_score raises. It raises the same integrity error (rule 6)."""
    session_id = uuid4()
    _seed_submitted_session(session_id)
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    result = _score_result(session_id, score_run_id=UUID(run["id"]))
    scoring_repository.save_score(result)
    # A report exists (e.g. written out-of-band or left behind) but its run never
    # completed to current.
    stale_report = Report(
        session_id=session_id,
        score_result=result,
        interpretation=Interpretation(summary="stale"),
    )
    scoring_repository.save_report(stale_report)

    with pytest.raises(ScoreServingIntegrityError):
        scoring_repository.get_score(session_id)
    with pytest.raises(ScoreServingIntegrityError):
        scoring_repository.get_report(session_id)
    with pytest.raises(ScoreServingIntegrityError):
        scoring_repository.get_reports([session_id], tenant_id="tenant_a")


def test_get_report_returns_none_when_unscored(client) -> None:
    """Finding 4: None is retained only when neither result nor report exists."""
    session_id = uuid4()
    _seed_submitted_session(session_id)
    assert scoring_repository.get_score(session_id) is None
    assert scoring_repository.get_report(session_id) is None
    assert scoring_repository.get_reports([session_id], tenant_id="tenant_a") == {}


def test_get_report_serves_the_completed_current_report(client) -> None:
    """Serve the completed current result after a superseded attempt."""
    store = scoring_repository._store
    session_id = uuid4()
    _seed_submitted_session(session_id)
    run1 = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    _finalize_via_store(store, session_id, run1["id"], overall=0.60)
    run2 = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    second = _finalize_via_store(store, session_id, run2["id"], overall=0.90)

    served = scoring_repository.get_score(session_id)
    report = scoring_repository.get_report(session_id)
    assert served is not None and served.id == second.id
    assert report is not None and report.score_result.id == second.id
    summary = scoring_repository.get_reports([session_id], tenant_id="tenant_a")[session_id].score_result
    fields = ('overall_score', 'scored_at', 'needs_human_review', 'trigger_codes', 'id')
    assert [getattr(summary, key) for key in fields] == [getattr(report.score_result, key) for key in fields]


def test_get_report_raises_when_report_tracks_a_non_serving_result(client) -> None:
    """Finding R3-2: current_serving_report must not serve a report whose embedded
    ``score_result.id`` is not the current serving result. Proving that *some*
    completed-current result exists is not enough — a stale report left from a
    superseded attempt would otherwise be served as current. The embedded id must
    match the serving result, or serving raises (rule 6)."""
    from app.models.entities import ReportModel

    store = scoring_repository._store
    session_id = uuid4()
    _seed_submitted_session(session_id)
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    _finalize_via_store(store, session_id, run["id"], overall=0.70)

    # Corrupt the report so its embedded result id no longer matches the current
    # serving result (as a stale report from a superseded attempt would).
    with SessionLocal() as db:
        row = db.execute(
            select(ReportModel).where(ReportModel.session_id == str(session_id))
        ).scalar_one()
        payload = dict(row.payload)
        payload["score_result"] = {**payload["score_result"], "id": str(uuid4())}
        row.payload = payload
        db.commit()

    with pytest.raises(ScoreServingIntegrityError):
        scoring_repository.get_report(session_id)
    with pytest.raises(ScoreServingIntegrityError):
        scoring_repository.get_reports([session_id], tenant_id="tenant_a")


def test_finalize_rejects_result_built_for_another_session(client) -> None:
    """Finding R4-2: finalize must reject a result whose session_id does not match
    the session being finalized — otherwise it persists a result cross-linked to
    the wrong session."""
    store = scoring_repository._store
    session_id = uuid4()
    other_session = uuid4()
    _seed_submitted_session(session_id)
    _seed_submitted_session(other_session)
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    # The result carries the WRONG session_id though it links this run.
    wrong = _score_result(other_session, score_run_id=UUID(run["id"]), overall=0.5)
    values = store.scores._values_for_write(str(wrong.id), wrong.model_dump(mode="json"))
    values["tenant_id"] = "tenant_a"
    report = {
        "session_id": str(session_id),
        "score_result": {"id": str(wrong.id), "score_run_id": run["id"]},
    }
    with pytest.raises(ValueError):
        store.finalize_score_attempt(
            tenant_id="tenant_a",
            session_id=str(session_id),
            run_id=run["id"],
            result_values=values,
            report_payload=report,
            scorer_version="0.2.0",
            model_id_served=None,
        )
    assert _result_rows(session_id) == []
    assert _result_rows(other_session) == []


def test_finalize_rejects_run_owned_by_another_session(client) -> None:
    """Finding R4-2: the promote must require the run belong to the session being
    finalized. A run_id from another session (even with an otherwise-consistent
    result/report) must not be promotable under this session's finalize."""
    store = scoring_repository._store
    session_id = uuid4()
    other_session = uuid4()
    _seed_submitted_session(session_id)
    _seed_submitted_session(other_session)
    other_run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(other_session),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    # Result/report name THIS session but link the OTHER session's run.
    result = _score_result(session_id, score_run_id=UUID(other_run["id"]), overall=0.5)
    values = store.scores._values_for_write(str(result.id), result.model_dump(mode="json"))
    values["tenant_id"] = "tenant_a"
    report = {
        "session_id": str(session_id),
        "score_result": {"id": str(result.id), "score_run_id": other_run["id"]},
    }
    with pytest.raises(ValueError):
        store.finalize_score_attempt(
            tenant_id="tenant_a",
            session_id=str(session_id),
            run_id=other_run["id"],
            result_values=values,
            report_payload=report,
            scorer_version="0.2.0",
            model_id_served=None,
        )
    # The other session's run was not promoted.
    runs = {run.id: run for run in _run_rows(other_session)}
    assert runs[other_run["id"]].status == "running"
    assert runs[other_run["id"]].is_current is False
    assert _result_rows(session_id) == []


def _finalize_with_report(store, session_id, run_id, *, embedded_score_result):
    """Finalize a run through the store with a hand-built report payload."""
    result = _score_result(session_id, score_run_id=UUID(run_id), overall=0.5)
    values = store.scores._values_for_write(str(result.id), result.model_dump(mode="json"))
    values["tenant_id"] = "tenant_a"
    store.finalize_score_attempt(
        tenant_id="tenant_a",
        session_id=str(session_id),
        run_id=run_id,
        result_values=values,
        report_payload={"session_id": str(session_id), "score_result": embedded_score_result(result)},
        scorer_version="0.2.0",
        model_id_served=None,
    )


def test_finalize_rejects_report_missing_embedded_score_run_id(client) -> None:
    """Finding R5-2: the report's embedded score_result.score_run_id is required
    and must equal the run being finalized. A report that omits it must not slip
    through — the run linkage is exactly what ties the report to this attempt."""
    store = scoring_repository._store
    session_id = uuid4()
    _seed_submitted_session(session_id)
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    with pytest.raises(ValueError):
        _finalize_with_report(
            store,
            session_id,
            run["id"],
            embedded_score_result=lambda result: {"id": str(result.id)},  # no score_run_id
        )
    assert _result_rows(session_id) == []


def test_finalize_rejects_report_with_wrong_embedded_score_run_id(client) -> None:
    """Finding R5-2: a report whose embedded score_run_id names a different run
    than the one being finalized is rejected."""
    store = scoring_repository._store
    session_id = uuid4()
    _seed_submitted_session(session_id)
    run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    with pytest.raises(ValueError):
        _finalize_with_report(
            store,
            session_id,
            run["id"],
            embedded_score_result=lambda result: {
                "id": str(result.id),
                "score_run_id": str(uuid4()),  # not this run
            },
        )
    assert _result_rows(session_id) == []


def test_crashed_running_run_is_terminalized_on_reexecution(client) -> None:
    """Finding 2: a crashed attempt's orphan running run is failed on the job's
    next execution, before a new run is created — it never leaks and never
    displaces the last successful current result."""
    session_id = uuid4()
    _seed_submitted_session(session_id)

    # Attempt 1 completes successfully (the last good current result).
    good = _run_completed_attempt(session_id, overall=0.70, position=3)

    # Attempt 2 of the same job created a running run, then the worker died
    # (the except handler never ran) — an orphan.
    orphan = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
        job_id="job-x",
        job_attempt=2,
    )

    # The lease reclaim re-executes the handler (attempt 3): terminalize first.
    terminalized = terminalize_orphan_score_runs(tenant_id="tenant_a", job_id="job-x")
    assert terminalized == 1

    runs = {run.id: run for run in _run_rows(session_id)}
    assert runs[orphan["id"]].status == "failed"
    assert runs[orphan["id"]].is_current is False

    # The prior successful result is still served; no running run leaked.
    served = scoring_repository.get_score(session_id)
    assert served is not None and served.id == good.id
    assert not any(run.status == "running" for run in runs.values())


def test_finalize_transaction_rolls_back_flushed_rows_on_pre_commit_fault(client) -> None:
    """Finding R3-5: the finalizer is one unit of work. This proves rollback of
    rows that were actually WRITTEN (flushed) to the DB mid-transaction, not
    merely staged — the old test faulted before any flush (autoflush is off), so
    it only proved unstaged objects were never written. A ``before_commit``
    listener forces the staged result + report (and the already-emitted demote +
    CAS-promote) to flush, then raises before the commit. A FRESH connection then
    confirms nothing the faulted attempt emitted survived: no orphan result, no
    report ahead of the flip, and the last successful current result untouched."""
    from sqlalchemy import event
    from sqlalchemy.orm import Session as SASession

    store = scoring_repository._store
    session_id = uuid4()
    _seed_submitted_session(session_id)

    # A first attempt is finalized through the store (result + report + current).
    good_run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    good = _finalize_via_store(store, session_id, good_run["id"], overall=0.70)

    # A second attempt starts; its finalize will be faulted after its writes have
    # been flushed to the DB but before the transaction commits.
    bad_run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
    )
    bad_result = _score_result(session_id, score_run_id=UUID(bad_run["id"]), overall=0.95)
    bad_values = store.scores._values_for_write(str(bad_result.id), bad_result.model_dump(mode="json"))
    bad_values["tenant_id"] = "tenant_a"
    bad_report = Report(
        session_id=session_id,
        score_result=bad_result,
        interpretation=Interpretation(summary="bad"),
    ).model_dump(mode="json")

    state = {"fired": False}

    def flush_then_fault(session) -> None:
        # before_commit fires before the commit's own flush. Only target the
        # finalize transaction that staged the bad result, then force those staged
        # rows to be WRITTEN to the DB (within the still-open transaction) and
        # fault — so the assertions below prove emitted intermediate writes roll
        # back, from a connection that never saw the aborted transaction.
        if state["fired"]:
            return
        if not any(
            isinstance(obj, ScoreResultModel) and obj.id == str(bad_result.id)
            for obj in session.new
        ):
            return
        state["fired"] = True
        session.flush()
        raise RuntimeError("injected post-flush pre-commit fault")

    event.listen(SASession, "before_commit", flush_then_fault)
    try:
        with pytest.raises(RuntimeError, match="injected post-flush pre-commit fault"):
            store.finalize_score_attempt(
                tenant_id="tenant_a",
                session_id=str(session_id),
                run_id=bad_run["id"],
                result_values=bad_values,
                report_payload=bad_report,
                scorer_version="0.2.0",
                model_id_served=None,
            )
    finally:
        event.remove(SASession, "before_commit", flush_then_fault)

    assert state["fired"] is True  # the fault fired after an explicit flush

    # From a FRESH connection: the faulted attempt persisted nothing. One result
    # row (the good one), the report still tracks the good result, the good run
    # stays current, and the faulted run is neither promoted nor failed.
    rows = _result_rows(session_id)
    assert len(rows) == 1
    assert UUID(rows[0].id) == good.id

    served = scoring_repository.get_score(session_id)
    assert served is not None and served.id == good.id

    report = scoring_repository.get_report(session_id)
    assert report is not None and report.score_result.id == good.id

    runs = {run.id: run for run in _run_rows(session_id)}
    assert runs[good_run["id"]].is_current is True
    assert runs[good_run["id"]].status == "completed"
    assert runs[bad_run["id"]].status == "running"
    assert runs[bad_run["id"]].is_current is False


def test_finalize_refused_when_run_no_longer_running(client) -> None:
    """Finding 3: a late worker whose run was terminalized (failed) by a lease
    reclaim cannot resurrect it as completed/current and overwrite the reclaim
    worker's result. The finalizer fences on ``status='running'``."""
    store = scoring_repository._store
    session_id = uuid4()
    _seed_submitted_session(session_id)

    # The reclaim worker's attempt is current. Its owning job row exists at
    # attempt 2 (the finalizer fails closed on a missing job — finding R3-1).
    ensure_job_run("job-race", attempt_count=2, session_id=session_id)
    winner_run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
        job_id="job-race",
        job_attempt=2,
    )
    winner = _finalize_via_store(store, session_id, winner_run["id"], overall=0.80)

    # The late worker's run was terminalized to ``failed`` by the reclaim.
    stale_run = record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="running",
        is_current=False,
        job_id="job-race",
        job_attempt=1,
    )
    complete_score_run(
        tenant_id="tenant_a", session_id=str(session_id), run_id=stale_run["id"], status="failed"
    )
    stale_result = _score_result(session_id, score_run_id=UUID(stale_run["id"]), overall=0.25)
    stale_values = store.scores._values_for_write(str(stale_result.id), stale_result.model_dump(mode="json"))
    stale_values["tenant_id"] = "tenant_a"

    with pytest.raises(ScoreAttemptSupersededError):
        store.finalize_score_attempt(
            tenant_id="tenant_a",
            session_id=str(session_id),
            run_id=stale_run["id"],
            result_values=stale_values,
            report_payload={
                "session_id": str(session_id),
                "score_result": {"id": str(stale_result.id), "score_run_id": stale_run["id"]},
            },
            scorer_version="0.2.0",
            model_id_served=None,
        )

    # The reclaim worker's result is still the only served one; the late
    # worker's result row was never inserted.
    rows = _result_rows(session_id)
    assert len(rows) == 1 and UUID(rows[0].id) == winner.id
    served = scoring_repository.get_score(session_id)
    assert served is not None and served.id == winner.id
    runs = {run.id: run for run in _run_rows(session_id)}
    assert runs[winner_run["id"]].is_current is True
    assert sum(1 for run in runs.values() if run.is_current) == 1


def test_worker_completion_skipped_when_lease_reclaimed(client, monkeypatch) -> None:
    """Finding 3 (CAS job completion): a worker whose lease was reclaimed
    mid-execution must not write terminal job state — that would clobber the
    reclaim worker's outcome. The completion path CAS-guards on the claimed
    attempt still owning the job row."""
    import app.services.jobs as jobs_mod
    from datetime import datetime, timezone
    from app.db.router import get_session_for_tenant
    from app.models.jobs import JobRunModel
    from app.services.jobs import process_jobs_once

    session_id = uuid4()
    _seed_submitted_session(session_id)

    job_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with get_session_for_tenant("tenant_a") as db:
        db.add(
            JobRunModel(
                id=job_id,
                tenant_id="tenant_a",
                created_by="tester",
                job_type="score",
                target_type="session",
                target_id=str(session_id),
                status="pending",
                request_payload={"session_id": str(session_id)},
                attempt_count=0,
                max_attempts=2,
                created_at=now,
                updated_at=now,
                next_attempt_at=now,
            )
        )
        db.commit()

    def racing_executor(job):
        # Simulate a concurrent lease reclaim advancing the attempt while this
        # (now-stale) worker is still executing.
        with get_session_for_tenant(job.tenant_id) as db:
            row = db.get(JobRunModel, job.id)
            row.attempt_count = int(row.attempt_count) + 1
            row.lease_owner = "worker-reclaim"
            db.commit()
        return {"executed_by": "stale-worker"}

    monkeypatch.setattr(jobs_mod, "_execute_job_with_principal", racing_executor)
    assert process_jobs_once(worker_id="worker-stale") is True

    # The stale worker did not overwrite the job row: no result payload written,
    # status not flipped to completed, and the reclaim owner is intact.
    with get_session_for_tenant("tenant_a") as db:
        row = db.get(JobRunModel, job_id)
        assert row.result_payload is None
        assert row.status != "completed"
        assert row.lease_owner == "worker-reclaim"


def test_superseded_failure_preserves_original_validation_error(client, monkeypatch, caplog) -> None:
    """Finding R5-3: a contract failure whose worker was reclaimed mid-execution
    takes the superseded branch (roll back, do not touch the reclaimed job). The
    stable error code remains discoverable without logging raw score-job detail
    or modifying the reclaimed job."""
    import json as _json
    import logging

    import app.services.jobs as jobs_mod
    from datetime import datetime, timezone
    from app.db.router import get_session_for_tenant
    from app.models.jobs import JobRunModel
    from app.services.jobs import process_jobs_once

    session_id = uuid4()
    _seed_submitted_session(session_id)

    job_id = str(uuid4())
    now = datetime.now(timezone.utc)
    with get_session_for_tenant("tenant_a") as db:
        db.add(
            JobRunModel(
                id=job_id,
                tenant_id="tenant_a",
                created_by="tester",
                job_type="score",
                target_type="session",
                target_id=str(session_id),
                status="pending",
                request_payload={"session_id": str(session_id)},
                attempt_count=0,
                max_attempts=2,
                created_at=now,
                updated_at=now,
                next_attempt_at=now,
            )
        )
        db.commit()

    validation_message = "report score_result.score_run_id != finalize run"

    def racing_failing_executor(job):
        # A concurrent reclaim advances the attempt (this worker is now stale) ...
        with get_session_for_tenant(job.tenant_id) as db:
            row = db.get(JobRunModel, job.id)
            row.attempt_count = int(row.attempt_count) + 1
            row.lease_owner = "worker-reclaim"
            db.commit()
        # ... and then this stale worker's execution fails with a contract error.
        raise ValueError(validation_message)

    monkeypatch.setattr(jobs_mod, "_execute_job_with_principal", racing_failing_executor)

    with caplog.at_level(logging.INFO, logger="aiw.jobs"):
        assert process_jobs_once(worker_id="worker-stale") is True

    # The reclaimed job was not modified (superseded path rolled back).
    with get_session_for_tenant("tenant_a") as db:
        row = db.get(JobRunModel, job_id)
        assert row.status != "failed_permanent"
        assert row.result_payload is None
        assert row.lease_owner == "worker-reclaim"

    # The superseded-path log keeps the stable code without candidate-derived detail.
    superseded_logs = []
    for record in caplog.records:
        try:
            payload = _json.loads(record.getMessage())
        except (ValueError, TypeError):
            continue
        if payload.get("status") == "superseded":
            superseded_logs.append(payload)
    assert superseded_logs, "no superseded log emitted"
    assert any(log.get("error_code") == "validation_error" for log in superseded_logs)
    assert all(log.get("error_detail") is None for log in superseded_logs)


# Evaluator request fingerprints for score replay.


def _a4_evaluator_request_kwargs(**overrides):
    """A representative evaluator ``request_kwargs`` (what LiteLLMProvider builds).

    Includes the semantic components the fingerprint covers (model, system
    prompt as the role=system message, user message, params, response_format)
    plus the transport fields (base_url / api_key / timeout / custom_llm_provider)
    the fingerprint must ignore.
    """
    base = {
        "model": "bedrock/global.anthropic.claude-opus-4-6-v1",
        "messages": [
            {
                "role": "system",
                "content": "You are AI-Ready Workforce's assessment evaluator. Return valid JSON only.",
            },
            {"role": "user", "content": "Score the data_hygiene dimension for this candidate memo."},
        ],
        "response_format": {"type": "json_object"},
        "reasoning_effort": "high",
        "base_url": "https://litellm.local/v1",
        "api_key": "sk-test",
        "timeout": 45.0,
        "custom_llm_provider": "openai",
    }
    base.update(overrides)
    return base


# --- Fingerprint: determinism + per-component perturbation -------------------


def test_a4_request_fingerprint_is_deterministic_across_two_computations(client) -> None:
    """Same semantic request -> same fingerprint, computed twice from two
    independently-built dicts (no wall-clock / uuid contamination)."""
    from app.providers.request_fingerprint import compute_request_fingerprint

    first = compute_request_fingerprint(_a4_evaluator_request_kwargs())
    second = compute_request_fingerprint(_a4_evaluator_request_kwargs())
    assert isinstance(first, str)
    assert len(first) == 64 and all(c in "0123456789abcdef" for c in first)
    assert first == second


def test_a4_request_fingerprint_each_component_independently_perturbs(client) -> None:
    """Changing ANY semantic component (model, system prompt, messages, params,
    response_format) changes the fingerprint; all five differ from the base and
    from each other."""
    from app.providers.request_fingerprint import compute_request_fingerprint

    base_kwargs = _a4_evaluator_request_kwargs()
    base = compute_request_fingerprint(base_kwargs)

    # model
    fp_model = compute_request_fingerprint(_a4_evaluator_request_kwargs(model="gemini/gemini-3.1-pro-preview"))
    # system prompt (the role=system message)
    sys_msgs = [dict(m) for m in base_kwargs["messages"]]
    sys_msgs[0] = {**sys_msgs[0], "content": sys_msgs[0]["content"] + " Be terse."}
    fp_system = compute_request_fingerprint(_a4_evaluator_request_kwargs(messages=sys_msgs))
    # user message (the role=user message)
    user_msgs = [dict(m) for m in base_kwargs["messages"]]
    user_msgs[1] = {**user_msgs[1], "content": "Score the communication dimension instead."}
    fp_messages = compute_request_fingerprint(_a4_evaluator_request_kwargs(messages=user_msgs))
    # params
    fp_params = compute_request_fingerprint(_a4_evaluator_request_kwargs(reasoning_effort="low"))
    # response_format
    fp_response_format = compute_request_fingerprint(
        _a4_evaluator_request_kwargs(response_format={"type": "text"})
    )

    perturbations = {base, fp_model, fp_system, fp_messages, fp_params, fp_response_format}
    # Base + five perturbations that each move the fingerprint => six distinct values.
    assert len(perturbations) == 6, perturbations


def test_a4_request_fingerprint_ignores_transport_fields(client) -> None:
    """Transport-only changes (api_key / base_url / timeout) must NOT move the
    fingerprint — they don't affect the model output and would otherwise leak or
    vary the key across environments (the 'no contamination' contract)."""
    from app.providers.request_fingerprint import compute_request_fingerprint

    base = compute_request_fingerprint(_a4_evaluator_request_kwargs())
    assert base == compute_request_fingerprint(_a4_evaluator_request_kwargs(api_key="sk-other"))
    assert base == compute_request_fingerprint(_a4_evaluator_request_kwargs(base_url="https://other.local/v1"))
    assert base == compute_request_fingerprint(_a4_evaluator_request_kwargs(timeout=99.0))
    assert base == compute_request_fingerprint(_a4_evaluator_request_kwargs(max_retries=0))


def test_a4_request_fingerprint_is_cross_process_deterministic(client) -> None:
    """Same request hashes identically in a fresh process under a different
    PYTHONHASHSEED — the replay fingerprint is not order/seed dependent."""
    import json
    import os
    import subprocess
    import sys

    from app.providers.request_fingerprint import compute_request_fingerprint

    request_kwargs = _a4_evaluator_request_kwargs()
    in_process = compute_request_fingerprint(request_kwargs)

    api_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    child_code = (
        "import json, sys; "
        "from app.providers.request_fingerprint import compute_request_fingerprint; "
        "print(compute_request_fingerprint(json.loads(sys.stdin.read())))"
    )
    for seed in ("0", "12345"):
        result = subprocess.run(
            [sys.executable, "-c", child_code],
            input=json.dumps(request_kwargs),
            capture_output=True,
            text=True,
            cwd=api_dir,
            env={**os.environ, "PYTHONHASHSEED": seed},
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == in_process, f"seed={seed}"


# --- Live scoring records A4 fields (fingerprint, params, run id, dimension, ordinals) ---


# --- Replay happy path: cached scoring + live summary, exact reproduction ---


# --- Cache miss: purge/omit a cached body -> explicit failure, no promotion ---


# --- Cache lookup error taxonomy (miss / purged / ambiguous) ----------------


@pytest.mark.parametrize("with_metadata", [True, False])
def test_call_record_persists_optional_gateway_metadata(client, with_metadata):
    from app.models.model_calls import LLMCallRecordModel
    from app.providers.llm_call_context import LLMCallContext
    from app.db.llm_call_records import record_llm_call

    metadata = dict(gateway_call_id="gateway-call", upstream_response_id="upstream-response",
                    gateway_duration_ms=1441, gateway_overhead_ms=134, gateway_attempted_retries=2,
                    gateway_attempted_fallbacks=0, upstream_model="vertex_ai/gemini-3.8-flash")
    record_llm_call(
        agent_type="evaluator", provider="litellm", model_id_called="gemini/gemini-3.8-flash",
        model_id_served="nto.gemini-3.8-flash",
        context=LLMCallContext(tenant_id="tenant_a", purpose="score_dimension"),
        request_fingerprint="a" * 64, request_params={}, raw_response_body="{}", latency_ms=1600,
        **(metadata if with_metadata else {}),
    )
    with SessionLocal() as db:
        record = db.execute(select(LLMCallRecordModel)).scalar_one()
    assert {key: getattr(record, key) for key in metadata} == (metadata if with_metadata else dict.fromkeys(metadata))


def _record_lookup_score_run(session_id) -> str:
    _seed_submitted_session(session_id)
    return record_score_run(
        tenant_id="tenant_a",
        session_id=str(session_id),
        scorer_version="0.2.0",
        rubric=_rubric(),
        status="completed",
        is_current=True,
        mode="live",
    )["id"]


# --- Per-purpose replay profiles (strict-schema slice) ----------------------
