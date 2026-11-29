"""Which stored job results carry a retired score (L541).

Six job types keep score-derived content in result_payload. A job of one of them is retired when the score its
result came from has a protocol other than steps_v1, and also when that score cannot be found (fail closed):
- score: the score_results rows of the score_runs rows that name the job;
- export: the score_results row that result_payload["json"]["score_result"]["id"] names;
- interpretation_generate and session_digest_refresh: the served score of request_payload["session_id"];
- fairness_smoke_run: the served score of each session in result_payload["evidence_refs"]["analyzed_session_ids"];
- candidate_debrief_summary: the score_results row that request_payload["score_result_id"] names.
Named results from non-current lab_import runs are also retired.
A job that is not completed (a failed job keeps its error, a running job its stage), a job with no
result_payload, a digest with no trigger codes and a fairness run with no analyzed session hold no score and are
not retired. GET /v1/jobs/{id}/result and the operator candidate-data export both decide here, and so do the stored
copies of such results in app.services.retired_copies.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from app.db.router import get_session_for_tenant
from app.models.entities import ScoreResultModel, ScoreRunModel
from app.models.jobs import JobRunModel
from app.models.score_promotions import ScorePromotionModel
from app.schemas.score_protocols import UNSET_SCORING_PROTOCOL, is_retired_protocol

_SESSION_TYPES = frozenset({"interpretation_generate", "session_digest_refresh"})
_RESULT_TYPES = frozenset({"export", "candidate_debrief_summary"})
SCORE_BEARING_JOB_TYPES = frozenset({"score", "fairness_smoke_run", *_SESSION_TYPES, *_RESULT_TYPES})


@dataclass(frozen=True)
class StoredScores:
    """The protocols of one tenant's stored scores: by the job that wrote them, by served session and by result id."""

    by_job: dict[str, set[str]]
    served: dict[str, set[str]]
    by_result: dict[str, str]
    promotions: dict[str, tuple[datetime, str]] = field(default_factory=dict)
    unserved_lab_results: set[str] = field(default_factory=set)

    @classmethod
    def from_rows(cls, score_runs: Iterable[ScoreRunModel], score_results: Iterable[ScoreResultModel],
                  promotions: Iterable[ScorePromotionModel] = ()) -> StoredScores:
        runs = {row.id: row for row in score_runs}
        by_run: dict[str, set[str]] = defaultdict(set)
        by_result: dict[str, str] = {}
        unserved_lab_results = set()
        for result in score_results:
            by_run[result.score_run_id].add(result.scoring_protocol)
            by_result[result.id] = result.scoring_protocol
            run = runs.get(result.score_run_id)
            if run is not None and run.mode == "lab_import" and not run.is_current:
                unserved_lab_results.add(result.id)
        by_job: dict[str, set[str]] = defaultdict(set)
        served: dict[str, set[str]] = defaultdict(set)
        for run in runs.values():
            if run.job_id:
                by_job[run.job_id] |= by_run[run.id]
            if run.is_current and run.status == "completed":
                served[run.session_id] |= by_run[run.id]
        prior = {row.session_id: (row.created_at, next(iter(by_run[row.prior_run_id]), UNSET_SCORING_PROTOCOL))
                 for row in promotions}
        return cls(by_job=dict(by_job), served=dict(served), by_result=by_result, promotions=prior,
                   unserved_lab_results=unserved_lab_results)


def retired_job_protocol(job: JobRunModel, scores: StoredScores) -> str | None:
    """The retired protocol of the score in the job's result, or None for a result with no retired score."""
    if job.job_type not in SCORE_BEARING_JOB_TYPES or job.status != "completed" or job.result_payload is None:
        return None
    if job.job_type == "score":
        return _retired(scores.by_job.get(job.id, ()))
    return retired_copy_protocol(job.job_type, job.request_payload or {}, job.result_payload, scores,
                                 written_at=job.created_at)


def retired_copy_protocol(
    job_type: str, request: dict[str, Any], result: dict[str, Any], scores: StoredScores, *, written_at: Any = None,
) -> str | None:
    """The retired protocol of the score in a stored result of a score-bearing job type other than score, or None."""
    if job_type in _RESULT_TYPES:
        named = _named_result(job_type, request, result)
        if named in scores.unserved_lab_results:
            return UNSET_SCORING_PROTOCOL
        protocol = scores.by_result.get(named) if named else None
        return _retired([protocol] if protocol else ())
    sessions = _scored_sessions(job_type, request, result)
    if sessions is None:
        return UNSET_SCORING_PROTOCOL
    for session_id in sessions:
        prior = scores.promotions.get(session_id)
        if prior is not None:
            date = written_at if written_at is not None else request.get("score_copy_created_at")
            if date is None or _date(date) <= prior[0]:
                return prior[1]
        protocol = _retired(scores.served.get(session_id, ()))
        if protocol is not None:
            return protocol
    return None


def scored_refs(job_type: str, request: dict[str, Any], result: dict[str, Any]) -> tuple[list[str], list[str]]:
    """The session ids and the score_results ids that decide a stored result of the job type."""
    named = _named_result(job_type, request, result)
    return _scored_sessions(job_type, request, result) or [], [named] if named else []


def load_stored_scores(db: Session, tenant_id: str, session_ids: Collection[str], result_ids: Collection[str], *,
                       job_id: str | None = None) -> StoredScores:
    """The score runs of the sessions (and of the job), their results and the named results, read under the tenant."""
    named_runs = select(ScoreResultModel.score_run_id).where(
        ScoreResultModel.tenant_id == tenant_id, ScoreResultModel.id.in_(list(result_ids)))
    run_filters: list[ColumnElement[bool]] = [ScoreRunModel.session_id.in_(list(session_ids)), ScoreRunModel.id.in_(named_runs)]
    if job_id is not None:
        run_filters.append(ScoreRunModel.job_id == job_id)
    runs = db.scalars(select(ScoreRunModel).where(ScoreRunModel.tenant_id == tenant_id, or_(*run_filters))).all()
    results = db.scalars(select(ScoreResultModel).where(ScoreResultModel.tenant_id == tenant_id, or_(
        ScoreResultModel.score_run_id.in_([run.id for run in runs]), ScoreResultModel.id.in_(list(result_ids)),
    ))).all()
    promotions = db.scalars(select(ScorePromotionModel).where(
        ScorePromotionModel.tenant_id == tenant_id, ScorePromotionModel.session_id.in_(list(session_ids)))).all()
    return StoredScores.from_rows(runs, results, promotions)


def _date(value: Any) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


def retired_job_result(job_id: UUID, tenant_id: str) -> str | None:
    """retired_job_protocol of one job, read under its tenant."""
    with get_session_for_tenant(tenant_id) as db:
        job = db.get(JobRunModel, str(job_id))
        if job is None or job.tenant_id != tenant_id or job.job_type not in SCORE_BEARING_JOB_TYPES:
            return None
        sessions, results = scored_refs(job.job_type, job.request_payload or {}, job.result_payload or {})
        return retired_job_protocol(job, load_stored_scores(db, tenant_id, sessions, results, job_id=job.id))


def _scored_sessions(job_type: str, request: dict[str, Any], result: dict[str, Any]) -> list[str] | None:
    """The sessions whose served score the result holds; None when the result does not name them."""
    if job_type in _SESSION_TYPES:
        if job_type == "session_digest_refresh":
            facts = result.get("facts_json")
            if not isinstance(facts, dict) or not isinstance(facts.get("trigger_codes"), list):
                return None
            if not facts["trigger_codes"]:
                return []
        session_id = request.get("session_id")
        return [str(session_id)] if session_id else None
    if job_type == "fairness_smoke_run":
        sessions = (result.get("evidence_refs") or {}).get("analyzed_session_ids")
        return [str(item) for item in sessions] if isinstance(sessions, list) else None
    return []


def _named_result(job_type: str, request: dict[str, Any], result: dict[str, Any]) -> str | None:
    """The score_results row id that an export's score or a debrief's request names."""
    if job_type == "export":
        score = (result.get("json") or {}).get("score_result")
        return str(score["id"]) if isinstance(score, dict) and score.get("id") else None
    if job_type == "candidate_debrief_summary" and request.get("score_result_id"):
        return str(request["score_result_id"])
    return None


def _retired(protocols: Collection[str]) -> str | None:
    """None when every protocol is steps_v1; else the first retired protocol, or unset when no score is found."""
    retired = {protocol for protocol in protocols if is_retired_protocol(protocol)}
    if protocols and not retired:
        return None
    return min(retired, default=UNSET_SCORING_PROTOCOL)
