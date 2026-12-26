"""Read queue metrics without scanning the tenant's completed job history."""
from datetime import datetime

from sqlalchemy import Integer, and_, case, cast, func, literal, select, true

from app.models.jobs import JobRunModel as Job, JobRunStatus


def _completion_metrics(recent, cutoff, dialect):
    if dialect == "sqlite":
        # SQLite stores timestamps as text and has no WITHIN GROUP aggregate.
        # The discrete percentile is the first duration covering 95% of jobs.
        elapsed = func.round((func.julianday(recent.c.terminal_at) - func.julianday(recent.c.created_at)) * 86400)
        duration = cast(func.max(elapsed, 0), Integer)
        ranked = select(
            duration.label("seconds"), func.cume_dist().over(order_by=duration).label("fraction"),
        ).where(recent.c.terminal_at >= cutoff).subquery()
        return select(
            func.count().label("recent_completion_count"),
            func.min(ranked.c.seconds).filter(ranked.c.fraction >= 0.95).label("recent_completion_p95_seconds"),
        ).subquery()

    elapsed = func.extract("epoch", recent.c.terminal_at - recent.c.created_at)
    duration = cast(case((elapsed > 0, elapsed), else_=0), Integer)
    return select(
        func.count().label("recent_completion_count"),
        func.percentile_disc(0.95).within_group(duration).label("recent_completion_p95_seconds"),
    ).where(recent.c.terminal_at >= cutoff).subquery()


def read_queue_metrics(db, tenant_id: str, supported_types: frozenset[str],
                       failure_cutoff: datetime, completion_cutoff: datetime):
    # Inline fixed statuses so generic prepared plans can prove the partial index predicates.
    pending = literal(JobRunStatus.PENDING.value, literal_execute=True)
    retrying = literal(JobRunStatus.RETRYING.value, literal_execute=True)
    running = literal(JobRunStatus.RUNNING.value, literal_execute=True)
    failed = literal(JobRunStatus.FAILED_PERMANENT.value, literal_execute=True)
    completed = literal(JobRunStatus.COMPLETED.value, literal_execute=True)
    supported = Job.job_type.in_(supported_types)
    waiting = select(
        func.count().filter(supported).label("backlog_count"),
        func.min(func.coalesce(Job.next_attempt_at, Job.created_at)).filter(supported).label("oldest_pending_at"),
        func.count().filter(Job.status == retrying).label("retrying_count"),
    ).where(Job.tenant_id == tenant_id, Job.status.in_((pending, retrying))).subquery()

    terminal_at = func.coalesce(Job.completed_at, Job.updated_at, Job.created_at)
    # Read the recent window once. Any success that recovers a recent failure
    # must also be at least as recent as the failure cutoff.
    # Inline the cutoff because a generic plan estimates a third of all jobs
    # when the range boundary is unknown.
    window_start = literal(min(failure_cutoff, completion_cutoff), literal_execute=True)
    # With forced RLS, PostgreSQL can filter COALESCE after scanning all tenant
    # rows. Match the two index ranges directly. updated_at is NOT NULL.
    in_window = (Job.completed_at >= window_start) | (
        Job.completed_at.is_(None) & (Job.updated_at >= window_start)
    )
    recent = select(
        Job.job_type, Job.created_at, terminal_at.label("terminal_at"),
    ).where(
        Job.tenant_id == tenant_id, Job.status == completed,
        in_window,
    ).cte("recent_completions")
    latest = select(
        recent.c.job_type, func.max(recent.c.terminal_at).label("last_success"),
    ).group_by(recent.c.job_type).subquery()
    unrecovered = latest.c.last_success.is_(None) | (latest.c.last_success < terminal_at)
    recent_failure = and_(Job.status == failed, terminal_at >= failure_cutoff)
    # A leased job counts by owner, even if the expiry is missing.
    failures_and_running = select(
        func.count().filter(Job.status == failed).label("failed_permanent_count"),
        func.count().filter(recent_failure).label("recent_failure_count"),
        func.count().filter(recent_failure, unrecovered).label("unrecovered_failure_count"),
        func.count().filter(Job.status == running, Job.lease_owner.is_not(None)).label("inflight_count"),
    ).outerjoin(latest, latest.c.job_type == Job.job_type).where(
        Job.tenant_id == tenant_id, Job.status.in_((running, failed)),
    ).subquery()

    completions = _completion_metrics(recent, completion_cutoff, db.get_bind().dialect.name)
    # Each aggregate returns one row even when no jobs match. Keep one snapshot for all counts.
    statement = select(waiting, failures_and_running, completions).select_from(
        waiting.join(failures_and_running, true()).join(completions, true())
    )
    return db.execute(statement).one()
