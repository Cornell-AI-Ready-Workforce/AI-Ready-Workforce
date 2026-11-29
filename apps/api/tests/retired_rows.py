"""Stored score rows of a protocol other than steps_v1, for L539 refusal tests.

No code path saves a retired row, so this helper writes the raw rows that the retired scorers left:
a completed current score run, a score_results row and its report, and the completed jobs whose results hold
a score. The payloads are synthetic.

RETIRED holds the stored-row data the tests plant: the two values the retired scorers wrote, a value that no code
knows, and None for a dump without the scoring_protocol key. A row of the None kind holds the column default in
score_results.scoring_protocol, as the rows from before that column do.
"""

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import update

from app.db.router import get_session_for_tenant
from app.db.session import SessionLocal
from app.models.entities import ReportModel, ScoreResultModel, ScoreRunModel
from app.models.instruments import TaskFamilyModel
from app.models.jobs import JobRunModel
from app.models.sessions import SessionModel
from app.services.score_run import RubricProvenance, record_score_run

CODE = "scoring_protocol_retired"
LEGACY, MOVES, UNKNOWN, MISSING = "legacy", "moves_v1", "unknown_v0", None
RETIRED = (LEGACY, MOVES, UNKNOWN, MISSING)
# The server default of score_results.scoring_protocol, until the schema change that drops it.
COLUMN_DEFAULT = LEGACY
# The bytes that export schema 1.10 writes, on origin/main and after, for a served receipt whose debrief has no
# scoring_protocol key. Exported data keeps this value; only refusal details name such a dump unset.
KEYLESS_RECEIPT_EXPORT = b'{"scoring_protocol":"legacy","score_status":"scoring_protocol_retired"}'
# The old scores a completed score job kept in its result payload.
JOB_PAYLOAD = {"overall_score": 0.6, "dimension_scores": {"discernment": 0.6}}


def label(protocol: str | None) -> str:
    """The kind's name for parameter ids, participant labels and idempotency keys."""
    return protocol or "missing_key"


def column_value(protocol: str | None) -> str:
    """The value that score_results.scoring_protocol holds for the kind."""
    return COLUMN_DEFAULT if protocol is None else protocol


def detail(protocol: str | None, *, dump: bool = False) -> str:
    """The refusal detail of the kind: a score_results read names the column value; a JSON dump read names its
    scoring_protocol key, or unset when the dump has none."""
    return f"{CODE}:{'unset' if dump and protocol is None else column_value(protocol)}"


def store_retired_score(session_id, *, protocol: str | None, tenant_id: str = "tenant_a") -> str:
    """Store a served row of the retired kind for the session; return its result id."""
    run = record_score_run(
        tenant_id=tenant_id, session_id=str(session_id), scorer_version="1.1.0" if protocol == MOVES else "0.36.0",
        rubric=RubricProvenance("test-rubric", "0.1.0", None),
    )
    result_id = str(uuid4())
    record = {"scorer_version": "1.1.0", "dimensions": {}} if protocol == MOVES else None
    # A dump names its stored value; the None kind leaves scoring_protocol out of the payload and the column.
    embedded = {"id": result_id, "session_id": str(session_id), "overall_score": 0.6, "dimension_scores": {"discernment": 0.6}}
    column = {} if protocol is None else {"scoring_protocol": protocol}
    embedded |= column | ({"session_record": record} if protocol == MOVES else {})
    with get_session_for_tenant(tenant_id) as db:
        db.add(ScoreResultModel(
            id=result_id, tenant_id=tenant_id, session_id=str(session_id), score_run_id=run["id"],
            objective_metrics={}, overall_score=0.6, dimension_scores={"discernment": 0.6}, **column,
            session_record=record, confidence=0.5, needs_human_review=True, scorer_version=run["scorer_version"],
            rubric_version="0.1.0", task_family_version="1.0.0", model_id="retired-model", llm_traces=[],
            dimension_evidence={}, trigger_codes=["verified_ai_use"], trigger_impacts=[],
            scored_at=datetime.now(timezone.utc),
        ))
        db.flush()
        db.add(ReportModel(
            session_id=str(session_id), tenant_id=tenant_id, score_result_id=result_id,
            payload={"session_id": str(session_id), "score_result": embedded, "interpretation": {"summary": "Stored."}},
        ))
        db.commit()
    return result_id


def job_payloads(job_type: str, session_id, result_id, protocol: str | None) -> tuple[dict, dict]:
    """The request and result payloads a score-bearing job of the type stored for the session's score."""
    session_id = str(session_id)
    if job_type == "export":
        # The exported score is a PublicScoreResult: it names its score_results row and has no scoring_protocol.
        score = {"id": str(result_id), "overall_score": 0.6}
        return {"session_id": session_id}, {"csv": "session_id,needs_human_review", "json": {"score_result": score}}
    if job_type == "interpretation_generate":
        return {"session_id": session_id}, {"session_id": session_id, "dimension_scores": {"discernment": 0.6}}
    if job_type == "session_digest_refresh":
        return {"session_id": session_id}, {"summary_text": "Score trigger codes: verified_ai_use.",
                                            "facts_json": {"trigger_codes": ["verified_ai_use"]}}
    if job_type == "fairness_smoke_run":
        return {}, {"evidence_refs": {"analyzed_session_ids": [session_id]}, "summary": {"mean_score": 0.6}}
    if job_type == "candidate_debrief_summary":
        return {"score_result_id": str(result_id)}, {"summary": "You checked the figures."}
    return {}, JOB_PAYLOAD


def store_job(job_type: str, session_id, *, request: dict, result: dict | None, run_id=None,
              tenant_id: str = "tenant_a") -> str:
    """Store a completed job of the type for the session; a score job also names the run it wrote. Return its id."""
    job_id, now = str(uuid4()), datetime.now(timezone.utc)
    with get_session_for_tenant(tenant_id) as db:
        db.add(JobRunModel(
            id=job_id, tenant_id=tenant_id, created_by="worker", job_type=job_type, target_type="session",
            target_id=str(session_id), status="completed", request_payload=request, result_payload=result,
            attempt_count=1, max_attempts=3, created_at=now, updated_at=now, completed_at=now,
        ))
        if run_id is not None:
            db.execute(update(ScoreRunModel).where(ScoreRunModel.id == str(run_id)).values(job_id=job_id, job_attempt=1))
        db.commit()
    return job_id


def plant_family_protocol(family_id, *, protocol: str | None) -> None:
    """Store the family's flow config on the retired kind, with no scoring binding. The None kind has no
    scoring_protocol key, as a stored flow_config dump of the legacy scorer."""
    with SessionLocal.begin() as db:
        family = db.get(TaskFamilyModel, str(family_id))
        flow = {key: value for key, value in family.flow_config.items() if key not in ("scoring_protocol", "scoring_binding")}
        family.flow_config = flow | ({} if protocol is None else {"scoring_protocol": protocol})


def freeze_retired_protocol(session_id, *, protocol: str | None, json_null: bool = False,
                            tenant_id: str = "tenant_a") -> None:
    """Freeze the session on the retired kind, as an open session from before L541 holds it.

    json_null with the None kind stores the key with a JSON null instead of leaving it out. The repository refuses a
    snapshot change (session_instrument_snapshot_immutable), so this writes the row.
    """
    with get_session_for_tenant(tenant_id) as db:
        snapshot = db.get(SessionModel, str(session_id)).instrument_snapshot
        flow = {key: value for key, value in snapshot["flow_config"].items() if key != "scoring_protocol"}
        # The None kind has no scoring_protocol key, as a flow_config dump of the legacy scorer.
        if protocol is not None or json_null:
            flow["scoring_protocol"] = protocol
        db.execute(update(SessionModel).where(SessionModel.id == str(session_id))
                   .values(instrument_snapshot={**snapshot, "flow_config": flow}))
        db.commit()
