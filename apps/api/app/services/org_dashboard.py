from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from math import isfinite
from statistics import mean, median

from app.schemas.org_portal import (
    OrgDashboardChangeStatistic,
    OrgDashboardDaily,
    OrgDashboardDimension,
    OrgDashboardGroup,
    OrgDashboardPeopleScored,
    OrgDashboardResponse,
    OrgDashboardScore,
    OrgDashboardSplit,
    OrgDashboardStatus,
    OrgDashboardTaskStatistic,
    OrgDashboardTime,
    OrgDashboardTotals,
    OrgDashboardWeek,
    OrgDashboardWindow,
)
from app.schemas.score_protocols import STEPS_KEYS, is_retired_protocol
from app.services.cohort_report import display_dimension_score
from fastapi import HTTPException
from sqlalchemy import String, func, literal, select
from sqlalchemy.dialects.postgresql import ARRAY

# Generic plans need the literal event type to match ix_event_logs_session_started.
SESSION_STARTED = literal("session_started", literal_execute=True)


def _id_rows(ids: list[str]):
    # One bind per set avoids the PostgreSQL parameter limit. Materializing each
    # set also prevents repeated invitation joins when tenant statistics are stale.
    return select(func.unnest(literal(ids, ARRAY(String))))


def employee_population(db, tenant_id):
    from app.models.assessments import (
        EmployeeLinkModel,
        EmployeeUploadBatchModel,
        AssessmentParticipantModel,
        AssessmentRunModel,
    )
    from app.repositories.score_run_results import AmbiguousScoreResult
    from app.repositories.serving_report_reads import serving_dimensions
    from app.repositories.session_reads import session_gates
    from app.models.events import (
        EventLogModel,
    )

    participant = AssessmentParticipantModel
    invitations = (
        select(participant.id, participant.attempt_group_id, participant.run_id,
               participant.session_id, EmployeeLinkModel.batch_id, EmployeeLinkModel.row_number)
        .join(EmployeeLinkModel, (EmployeeLinkModel.tenant_id == participant.organization_id) &
              (EmployeeLinkModel.participant_id == participant.id))
        .where(EmployeeLinkModel.tenant_id == tenant_id, participant.is_preview.is_(False),
               participant.revoked_at.is_(None), participant.run_id.is_not(None))
        .cte("invitations")
    )
    roots = db.execute(
        select(invitations, EmployeeUploadBatchModel, AssessmentRunModel)
        .join(EmployeeUploadBatchModel, (EmployeeUploadBatchModel.tenant_id == tenant_id) &
              (EmployeeUploadBatchModel.id == invitations.c.batch_id))
        .join(AssessmentRunModel, (AssessmentRunModel.organization_id == tenant_id) &
              (AssessmentRunModel.id == invitations.c.run_id))
        .order_by(EmployeeUploadBatchModel.created_at, EmployeeUploadBatchModel.id, invitations.c.row_number)
    ).all()
    if not roots:
        return []
    root_ids = _id_rows([root.id for root in roots])
    group_ids = _id_rows(list({root.attempt_group_id for root in roots if root.attempt_group_id}))
    attempt_query = (
        select(participant.id, participant.attempt_group_id, participant.attempt_index,
               participant.run_id, participant.revoked_at, participant.is_preview,
               participant.session_id, participant.submitted_at)
        .where(participant.organization_id == tenant_id, participant.session_id.is_not(None))
    )
    # Keep both lookups indexable and count a root in its own group only once.
    attempts = db.execute(
        attempt_query.where(participant.id.in_(root_ids)).union(
            attempt_query.where(participant.attempt_group_id.in_(group_ids))
        )
    ).all()
    session_ids = _id_rows([attempt.session_id for attempt in attempts])
    sessions = session_gates(db, tenant_id, session_ids)
    entries = dict(db.execute(select(EventLogModel.session_id, func.min(EventLogModel.created_at)).where(
        EventLogModel.tenant_id == tenant_id, EventLogModel.session_id.in_(session_ids),
        EventLogModel.event_type == SESSION_STARTED,
        EventLogModel.producer == 'session_lifecycle', EventLogModel.actor == 'system',
        EventLogModel.trust_class == 'server_authoritative').group_by(EventLogModel.session_id)).all())
    results = db.execute(serving_dimensions(tenant_id, session_ids=session_ids)).all()
    if any(row.serving_count > 1 for row in results):
        raise AmbiguousScoreResult()
    # L541: a retired score counts as no score; each outcome counts its retired sessions.
    retired = {row.session_id for row in results if is_retired_protocol(row.scoring_protocol)}
    live = [row for row in results if row.session_id not in retired]
    scores = {row.session_id: display_scores(row.dimension_scores) for row in live}
    grouped = {}
    for attempt in attempts:
        grouped.setdefault(attempt.attempt_group_id or attempt.id, []).append(attempt)
    outcomes = []
    for root in roots:
        batch, run = root.EmployeeUploadBatchModel, root.AssessmentRunModel
        root_session = sessions.get(root.session_id)
        if root_session and (root_session.status == 'void' or root_session.is_preview):
            continue
        eligible = [a for a in grouped.get(root.attempt_group_id or root.id, ())
            if a.run_id == run.id and not a.revoked_at and not a.is_preview and a.session_id in sessions
            and sessions[a.session_id].status != 'void' and not sessions[a.session_id].is_preview]
        by_index = {a.attempt_index or 1: a for a in eligible}
        required = len(run.attempt_keys)
        complete = required > 0 and all(i in by_index and by_index[i].submitted_at for i in range(1, required+1))
        entered = [entries[a.session_id] for a in eligible if a.session_id in entries]
        outcomes.append(EmployeeOutcome(
            entered_at=min(entered) if entered else None,
            completed_at=max(by_index[i].submitted_at for i in range(1, required+1)) if complete else None,
            task_1=scores.get(by_index[1].session_id, {}) if 1 in by_index else {},
            task_2=scores.get(by_index[2].session_id, {}) if 2 in by_index else {},
            retired_sessions=sum(attempt.session_id in retired for attempt in by_index.values()),
            task_count=required,
            group_id=batch.id, group_label=batch.file_name, scenario_id=batch.scenario_id,
            scenario_name=batch.scenario_name, uploaded_at=batch.created_at))
    return outcomes


def _assigned_skills(db, tenant_id, assigned, group, rows):
    """Use the local assignment when the selected window has no current scores."""
    from app.models.instruments import TaskFamilyModel

    scenarios = {row.scenario_id for row in rows}
    if group != 'all':
        scenarios = {group[4:]}
    elif not scenarios:
        scenarios = {row.scenario_id for row in assigned}
    if len(scenarios) != 1:
        return ()
    family_id = next((row.task_family_id for row in assigned if row.scenario_id in scenarios), None)
    if family_id is None:
        return ()
    dimensions = db.execute(select(TaskFamilyModel.scoring_config["dimensions"]).where(
        TaskFamilyModel.tenant_id == tenant_id, TaskFamilyModel.id == family_id,
    )).scalar_one()
    return dimensions or STEPS_KEYS


def read_dashboard(db, tenant_id, *, range_days, group=None):
    from app.models.assessments import EmployeeUploadBatchModel
    from app.services.org_portal import require_feature
    from app.services.scenarios import list_assignments

    require_feature(db, tenant_id, 'dashboard')
    assigned = list_assignments(db, tenant_id).items
    allowed = {row.scenario_id: row.scenario_name for row in assigned}
    population = employee_population(db, tenant_id)
    if group is None:
        first = next((row.scenario_id for row in population if row.scenario_id in allowed), None)
        group = 'scn:' + (first or next(iter(allowed))) if allowed else 'all'
    if group != 'all' and (not group.startswith('scn:') or group[4:] not in allowed):
        raise HTTPException(404, 'Dashboard group not found')
    rows = population if group == 'all' else [row for row in population if row.scenario_id == group[4:]]
    result = aggregate_dashboard(rows, range_days=range_days, now=datetime.now(timezone.utc), group=group)
    if not (result.people_scored.task_1 or result.people_scored.task_2):
        result.dimensions = _dimensions([], _assigned_skills(db, tenant_id, assigned, group, rows))
    task_counts = {row.task_count for row in assigned if group == 'scn:' + row.scenario_id}
    task_counts.update(row.task_count for row in rows if row.task_count is not None)
    result.scenario_task_count = next(iter(task_counts)) if group != 'all' and len(task_counts) == 1 else None
    result.groups = [OrgDashboardGroup(id='all', label='All employees')] + [OrgDashboardGroup(id='scn:'+key, label=name) for key, name in allowed.items()]
    batches = list(db.scalars(select(EmployeeUploadBatchModel).where(EmployeeUploadBatchModel.tenant_id == tenant_id)))
    result.totals.batch_count = sum(group == 'all' or batch.scenario_id == group[4:] for batch in batches)
    names = list({row.scenario_id: row.scenario_name for row in rows}.values())
    if group == 'all' and len({row.scenario_id for row in rows}) > 1:
        for score in [result.score, *result.dimensions, *(week.score for week in result.weeks)]:
            score.scenario_names = names
            for task in (score.task_1, score.task_2, score.change):
                task.disclosure_status = 'mixed_scenarios'
                task.mean = None
                if hasattr(task, 'share_at_4_plus'):
                    task.share_at_4_plus = None
    return result


@dataclass
class EmployeeOutcome:
    """One eligible invitation; individual values never leave the aggregator."""

    entered_at: datetime | None = None
    completed_at: datetime | None = None
    task_1: dict[str, float] = field(default_factory=dict)
    task_2: dict[str, float] = field(default_factory=dict)
    # Sessions of this outcome whose current score is retired (L541).
    retired_sessions: int = 0
    task_count: int | None = None
    group_id: str | None = None
    group_label: str = ""
    scenario_id: str = ""
    scenario_name: str = ""
    uploaded_at: datetime | None = None


def display_scores(dimension_scores):
    return {
        key: display_dimension_score(value)
        for key, value in dimension_scores.items()
        if key in STEPS_KEYS
        and isinstance(value, (float, int))
        and not isinstance(value, bool)
        and isfinite(value)
        and 0 <= value <= 1
    }


def _round(value):
    return float(Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _disclosure(count, completions):
    return "empty" if count == 0 else "suppressed" if count < 5 or completions < 5 else "visible"


def _task_stat(values, completions, *, unavailable=False):
    state = "unavailable" if unavailable and not values else _disclosure(len(values), completions)
    return OrgDashboardTaskStatistic(
        eligible_count=len(values),
        mean=_round(mean(values)) if state == "visible" else None,
        share_at_4_plus=float((Decimal(sum(v >= 4 for v in values)) / len(values)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )) if state == "visible" else None,
        disclosure_status=state,
    )


def _score(rows, key=None):
    def observed(scores):
        if key:
            return scores.get(key)
        return mean([scores[k] for k in STEPS_KEYS]) if all(k in scores for k in STEPS_KEYS) else None

    pairs = [(observed(row.task_1), observed(row.task_2)) for row in rows]
    first = [a for a, _ in pairs if a is not None]
    second = [b for _, b in pairs if b is not None]
    changes = [b - a for a, b in pairs if a is not None and b is not None]
    state = _disclosure(len(changes), len(rows))
    unavailable = key == "adaptive_flexibility"
    return OrgDashboardScore(
        task_1=_task_stat(first, len(rows), unavailable=unavailable),
        task_2=_task_stat(second, len(rows), unavailable=unavailable),
        change=OrgDashboardChangeStatistic(
            eligible_count=len(changes),
            mean=_round(mean(changes)) if state == "visible" else None,
            disclosure_status="unavailable" if unavailable and not changes else state,
        ),
    )


def _time(rows):
    values = sorted(
        (row.completed_at - row.entered_at).total_seconds() / 60
        for row in rows
        if row.entered_at and row.completed_at and row.completed_at >= row.entered_at
    )
    state = _disclosure(len(values), len(rows))
    if state != "visible":
        return OrgDashboardTime(eligible_count=len(values), disclosure_status=state)

    def percentile(fraction):
        position = (len(values) - 1) * fraction
        lower = int(position)
        upper = min(lower + 1, len(values) - 1)
        return values[lower] + (values[upper] - values[lower]) * (position - lower)

    return OrgDashboardTime(
        eligible_count=len(values),
        disclosure_status=state,
        median=_round(median(values)),
        mean=_round(mean(values)),
        p25=_round(percentile(0.25)),
        p75=_round(percentile(0.75)),
    )


def _suppress_complement(total, weekly, fields):
    if total.disclosure_status != "visible":
        return
    hidden = sum(stat.eligible_count for stat in weekly if stat.disclosure_status == "suppressed")
    if hidden == 0 or hidden >= 5:
        return
    for complement in sorted((stat for stat in weekly if stat.disclosure_status == "visible"), key=lambda stat: stat.eligible_count):
        complement.disclosure_status = "suppressed"
        for attribute in fields:
            setattr(complement, attribute, None)
        hidden += complement.eligible_count
        if hidden >= 5:
            return
    total.disclosure_status = "suppressed"
    for attribute in fields:
        setattr(total, attribute, None)


def _dimensions(completed, measured):
    return [
        OrgDashboardDimension(key=key, **_score(completed, key).model_dump())
        for key in (*STEPS_KEYS, "adaptive_flexibility")
        if key in measured or key == "adaptive_flexibility"
    ]


def aggregate_dashboard(rows, *, range_days, now, group="all"):
    now = now.astimezone(timezone.utc)
    end = now.date()
    start = end - timedelta(days=range_days - 1)

    def in_window(value, first=start, last=end):
        return value is not None and value <= now and first <= value.astimezone(timezone.utc).date() <= last

    completed = [row for row in rows if in_window(row.completed_at)]
    entered = sum(in_window(row.entered_at) for row in rows)
    all_entered = sum(row.entered_at is not None and row.entered_at <= now for row in rows)
    all_completed = sum(row.completed_at is not None and row.completed_at <= now for row in rows)
    groups = {row.group_id: row.group_label for row in rows if row.group_id}
    weeks = []
    last = end
    while last >= start:
        first = max(start, last - timedelta(days=6))
        cohort = [row for row in completed if in_window(row.completed_at, first, last)]
        score = _score(cohort)
        weeks.append(
            OrgDashboardWeek(
                start_date=first,
                end_date=last,
                entered=sum(in_window(row.entered_at, first, last) for row in rows),
                completed=len(cohort),
                score=score,
                time=_time(cohort),
            )
        )
        last = first - timedelta(days=1)
    total_score, total_time = _score(completed), _time(completed)
    for task in ("task_1", "task_2"):
        _suppress_complement(
            getattr(total_score, task), [getattr(week.score, task) for week in weeks], ("mean", "share_at_4_plus")
        )
    _suppress_complement(total_score.change, [week.score.change for week in weeks], ("mean",))
    _suppress_complement(total_time, [week.time for week in weeks], ("median", "mean", "p25", "p75"))
    splits = []
    for group_id, label in groups.items():
        count = sum(row.group_id == group_id for row in completed)
        splits.append(
            OrgDashboardSplit(
                id=group_id,
                label=label,
                completed=count,
                invited=sum(row.group_id == group_id for row in rows),
                share=count / len(completed) if completed else None,
            )
        )
    measured = {key for row in completed for scores in (row.task_1, row.task_2) for key in scores}
    return OrgDashboardResponse(
        window=OrgDashboardWindow(range_days=range_days, start_date=start, end_date=end, as_of=now),
        group=group,
        groups=[OrgDashboardGroup(id=key, label=label) for key, label in groups.items()],
        hero_completed=len(completed),
        retired_score_excluded_count=sum(row.retired_sessions for row in completed),
        split=sorted(splits, key=lambda row: (-row.completed, row.id)),
        daily=[
            OrgDashboardDaily(
                date=start + timedelta(days=i),
                entered=sum(
                    in_window(row.entered_at, start + timedelta(days=i), start + timedelta(days=i)) for row in rows
                ),
                completed=sum(
                    in_window(row.completed_at, start + timedelta(days=i), start + timedelta(days=i)) for row in rows
                ),
            )
            for i in range(range_days)
        ],
        totals=OrgDashboardTotals(
            invited=len(rows),
            entered=entered,
            entered_all_time=all_entered,
            completed_all_time=all_completed,
            entry_rate=all_entered / len(rows) if rows else None,
            completion_rate=all_completed / len(rows) if rows else None,
            batch_count=len(groups),
        ),
        time=total_time,
        score=total_score,
        people_scored=OrgDashboardPeopleScored(
            task_1=sum(bool(row.task_1) for row in completed),
            task_2=sum(bool(row.task_2) for row in completed),
            both=sum(bool(row.task_1 and row.task_2) for row in completed),
        ),
        dimensions=_dimensions(completed, measured),
        weeks=weeks,
        status=OrgDashboardStatus(
            not_started=len(rows) - all_entered,
            in_progress=all_entered - all_completed,
            completed=all_completed,
            links_issued=len(rows),
        ),
    )
