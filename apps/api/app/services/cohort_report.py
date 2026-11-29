from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from typing import Literal

from sqlalchemy import String, and_, func, literal, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement

from app.db.router import TenantRoutingError, get_session_for_tenant
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
)
from app.models.entities import (
    ScoreResultModel,
    ScoreRunModel,
)
from app.models.sessions import (
    SessionModel,
)
from app.schemas.contracts import (
    CohortFunnel,
    CohortGroupBreakdown,
    CohortReportResponse,
    DeliverableQualityBandCounts,
)
from app.schemas.contracts import FluencyBand
from app.schemas.score_protocols import SCORING_PROTOCOL_RETIRED, is_retired_score
from app.services.score_publication import score_publication


UNSPECIFIED_GROUP = "unspecified"
REPORTING_FLOOR = 5
_BASELINE_ATTEMPT_ROLE = "baseline_evidence"
_STARTED_STATUSES = frozenset({"active", "submitted", "scored"})
_SUBMITTED_STATUSES = frozenset({"submitted", "scored"})


class CohortReportStateError(RuntimeError):
    pass


class CohortReportUnavailableError(RuntimeError):
    pass


class CohortReportRunNotFoundError(LookupError):
    pass


@dataclass(frozen=True)
class CohortParticipantRow:
    session_id: str
    participant_id: str | None
    attempt_group_id: str | None
    attempt_index: int | None
    attempt_role: str | None
    status: str
    unit: str
    role: str
    dimension_scores: dict[str, float]
    deliverable_quality_band: FluencyBand = "not_yet_observed"
    run_id: str | None = None
    # The protocol of the current score; None when unscored. A retired one holds no dimension scores (L539).
    scoring_protocol: str | None = None

    @property
    def score_status(self) -> str | None:
        return SCORING_PROTOCOL_RETIRED if is_retired_score(self.scoring_protocol) else None


@dataclass(frozen=True)
class CohortGroupAggregate:
    key: str
    scored_participant_count: int
    dimension_distributions: dict[str, dict[int, int]]
    dimension_spreads: dict[str, tuple[int, int]]
    dimension_scored_counts: dict[str, int]
    band_counts: DeliverableQualityBandCounts


@dataclass(frozen=True)
class CohortReportReadModel:
    """Employer-facing cohort projection over session-derived people.

    ``participant_rows`` intentionally stays per-attempt for the R-5 export.
    Funnel ``invited`` comes from non-preview ``assessment_participants`` rows
    in the tenant (or in one run, when a run id is given), collapsing only rows
    linked by the same ``attempt_group_id``;
    it is not session-derived or clamped to later stages. A maximum-index observed
    ``baseline_evidence`` attempt means the required ``final_memo`` session has
    not been launched, so the person is neither submitted nor scored. Otherwise,
    a person is scored only when every observed attempt has a current score, and
    group averages use only the final attempt. Consequently, if a final attempt
    is scored while an earlier attempt is still pending, the person is
    intentionally not yet scored.
    """

    response: CohortReportResponse
    participant_rows: tuple[CohortParticipantRow, ...]


def _group_key(value: str) -> str:
    return value if value.strip() else UNSPECIFIED_GROUP


def _round_half_up(value: float) -> int:
    return int(value + 0.5)


def display_dimension_score(value: float) -> int:
    # Match fiveScale in apps/app/lib/dimension-labels.ts. Scale by five and
    # round half up. Apply the 1–5 display floor so an observed zero displays as 1.
    score = _round_half_up(value * 5)
    if not 0 <= score <= 5:
        raise CohortReportStateError(
            "cohort report contains a dimension score outside the display scale"
        )
    return max(1, score)


def band_counts(bands: list[FluencyBand]) -> DeliverableQualityBandCounts:
    return DeliverableQualityBandCounts(
        strong=bands.count("strong"),
        developing=bands.count("developing"),
        focus=bands.count("focus"),
        not_yet_observed=bands.count("not_yet_observed"),
    )


def _distribution_average(distribution: dict[int, int]) -> int:
    count = sum(distribution.values())
    if count == 0:
        raise CohortReportStateError(
            "cohort report cannot average an empty score distribution"
        )
    return _round_half_up(
        sum(score * score_count for score, score_count in distribution.items())
        / count
    )


def aggregate_cohort_groups(
    rows: list[CohortParticipantRow],
    *,
    group_field: Literal["unit", "role"],
) -> list[CohortGroupAggregate]:
    grouped: dict[str, list[list[CohortParticipantRow]]] = {}
    for attempts in _attempts_by_person(rows).values():
        final_attempt = _final_attempt(attempts)
        key = getattr(final_attempt, group_field)
        grouped.setdefault(key, []).append(attempts)

    aggregates: list[CohortGroupAggregate] = []
    for key in sorted(grouped):
        scored_rows = [
            _final_attempt(attempts)
            for attempts in grouped[key]
            if _person_is_scored(attempts)
        ]
        values_by_dimension: dict[str, list[float]] = {}
        for row in scored_rows:
            for dimension, raw_value in row.dimension_scores.items():
                value = float(raw_value)
                if not isfinite(value) or not 0.0 <= value <= 1.0:
                    raise CohortReportStateError(
                        "cohort report contains an invalid dimension score"
                    )
                values_by_dimension.setdefault(dimension, []).append(value)
        displayed_values_by_dimension = {
            dimension: [display_dimension_score(value) for value in values]
            for dimension, values in sorted(values_by_dimension.items())
        }
        aggregates.append(
            CohortGroupAggregate(
                key=key,
                scored_participant_count=len(scored_rows),
                dimension_distributions={
                    dimension: {
                        score: displayed_values.count(score)
                        for score in range(0, 6)
                    }
                    for dimension, displayed_values in displayed_values_by_dimension.items()
                },
                dimension_spreads={
                    dimension: (min(displayed_values), max(displayed_values))
                    for dimension, displayed_values in displayed_values_by_dimension.items()
                },
                dimension_scored_counts={
                    dimension: len(displayed_values)
                    for dimension, displayed_values in displayed_values_by_dimension.items()
                },
                band_counts=band_counts(
                    [row.deliverable_quality_band for row in scored_rows]
                ),
            )
        )
    return aggregates


def _person_key(row: CohortParticipantRow) -> str:
    return row.attempt_group_id or row.session_id


def _attempts_by_person(
    rows: list[CohortParticipantRow],
) -> dict[str, list[CohortParticipantRow]]:
    grouped: dict[str, list[CohortParticipantRow]] = {}
    for row in rows:
        grouped.setdefault(_person_key(row), []).append(row)
    return grouped


def _final_attempt(attempts: list[CohortParticipantRow]) -> CohortParticipantRow:
    if len(attempts) == 1:
        return attempts[0]
    if any(row.attempt_index is None for row in attempts):
        raise CohortReportStateError(
            "cohort report contains ambiguous attempt metadata"
        )
    final_index = max(row.attempt_index for row in attempts if row.attempt_index is not None)
    final_attempts = [row for row in attempts if row.attempt_index == final_index]
    if len(final_attempts) != 1:
        raise CohortReportStateError(
            "cohort report contains ambiguous attempt metadata"
        )
    return final_attempts[0]


def _person_is_scored(attempts: list[CohortParticipantRow]) -> bool:
    # Require the final attempt and a usable score for every attempt.
    return _person_has_required_final_attempt(attempts) and all(
        row.status == "scored" and row.score_status is None for row in attempts
    )


def _person_is_submitted(attempts: list[CohortParticipantRow]) -> bool:
    return _person_has_required_final_attempt(attempts) and all(
        row.status in _SUBMITTED_STATUSES for row in attempts
    )


def _person_has_required_final_attempt(
    attempts: list[CohortParticipantRow],
) -> bool:
    return _final_attempt(attempts).attempt_role != _BASELINE_ATTEMPT_ROLE


def _role_context_value(policy: dict, field: Literal["unit", "role"]) -> str:
    role_context = policy.get("role_context")
    if role_context is None:
        return UNSPECIFIED_GROUP
    if not isinstance(role_context, dict):
        raise CohortReportStateError(
            "cohort report contains invalid self-reported role context"
        )
    value = role_context.get(field)
    if value is None:
        return UNSPECIFIED_GROUP
    if not isinstance(value, str):
        raise CohortReportStateError(
            "cohort report contains invalid self-reported role context"
        )
    return _group_key(value)


def _optional_policy_text(policy: dict, field: str) -> str | None:
    value = policy.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise CohortReportStateError(
            "cohort report contains invalid participant metadata"
        )
    return value


def _optional_attempt_index(policy: dict) -> int | None:
    value = policy.get("attempt_index")
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool):
        raise CohortReportStateError(
            "cohort report contains invalid participant metadata"
        )
    return value


def _dimension_scores(value: object) -> dict[str, float]:
    if not isinstance(value, dict):
        raise CohortReportStateError(
            "cohort report contains invalid dimension scores"
        )
    scores: dict[str, float] = {}
    for raw_key, raw_score in value.items():
        if not isinstance(raw_key, str) or not raw_key:
            raise CohortReportStateError(
                "cohort report contains invalid dimension scores"
            )
        try:
            scores[raw_key] = float(raw_score)
        except (TypeError, ValueError) as exc:
            raise CohortReportStateError(
                "cohort report contains invalid dimension scores"
            ) from exc
    return scores


class _JsonType(FunctionElement[str]):
    """JSON type name of a JSON column, or of one top-level key in it.

    The projected policy fields lose JSON types on SQLite, which reads a
    JSON true as 1, so the loader checks types in SQL on both databases.
    """

    type = String()
    inherit_cache = True


@compiles(_JsonType, "postgresql")
def _json_type_postgresql(element: _JsonType, compiler, **kw) -> str:
    document, *key = (compiler.process(clause, **kw) for clause in element.clauses)
    return f"json_typeof({document} -> {key[0]})" if key else f"json_typeof({document})"


@compiles(_JsonType, "sqlite")
def _json_type_sqlite(element: _JsonType, compiler, **kw) -> str:
    document, *key = (compiler.process(clause, **kw) for clause in element.clauses)
    return f"json_type({document}, '$.\"' || {key[0]} || '\"')" if key else f"json_type({document})"


# PostgreSQL json_typeof says "boolean"; SQLite json_type says "true" or "false".
_JSON_BOOLEAN_TYPES = frozenset({"boolean", "true", "false"})


_POLICY_FIELDS = (
    "role_context",
    "assessment_participant_id",
    "attempt_group_id",
    "attempt_index",
    "attempt_role",
)


def _load_cohort_data(
    tenant_id: str,
    run_id: str | None = None,
) -> tuple[list[CohortParticipantRow], int, list[str]]:
    """Every tenant session with its run, the scope's invited count, and run order.

    Suppression in one scope depends on every other scope, so the rows always
    cover the whole tenant; ``assemble_cohort_report`` narrows them to the run.
    """
    current_scores = (
        select(
            ScoreResultModel.tenant_id.label("tenant_id"),
            ScoreResultModel.session_id.label("session_id"),
            ScoreResultModel.dimension_scores.label("dimension_scores"),
            ScoreResultModel.scoring_protocol.label("scoring_protocol"),
        )
        .join(
            ScoreRunModel,
            and_(
                ScoreRunModel.tenant_id == ScoreResultModel.tenant_id,
                ScoreRunModel.id == ScoreResultModel.score_run_id,
            ),
        )
        .where(ScoreRunModel.is_current.is_(True))
        .where(ScoreRunModel.status == "completed")
        .subquery()
    )
    statement = (
        select(
            SessionModel.id,
            SessionModel.status,
            *(
                SessionModel.policy[field].label(field)
                for field in _POLICY_FIELDS
            ),
            _JsonType(SessionModel.policy).label("policy_type"),
            _JsonType(SessionModel.policy, literal("attempt_index")).label(
                "attempt_index_type"
            ),
            current_scores.c.dimension_scores,
            current_scores.c.scoring_protocol,
            AssessmentParticipantModel.run_id,
        )
        .outerjoin(
            current_scores,
            and_(
                current_scores.c.tenant_id == SessionModel.tenant_id,
                current_scores.c.session_id == SessionModel.id,
            ),
        )
        # A session belongs to a run through the participant row that launched it.
        .outerjoin(
            AssessmentParticipantModel,
            and_(
                AssessmentParticipantModel.organization_id == SessionModel.tenant_id,
                AssessmentParticipantModel.session_id == SessionModel.id,
            ),
        )
        .where(SessionModel.tenant_id == tenant_id)
        .where(SessionModel.is_preview.is_(False))
        .where(SessionModel.status != "void")
        .order_by(SessionModel.id)
    )
    invitation_key = func.coalesce(
        AssessmentParticipantModel.attempt_group_id,
        AssessmentParticipantModel.id,
    )
    invited_statement = (
        select(func.count(func.distinct(invitation_key)))
        .select_from(AssessmentParticipantModel)
        .where(AssessmentParticipantModel.organization_id == tenant_id)
        .where(AssessmentParticipantModel.is_preview.is_(False))
    )
    if run_id is not None:
        invited_statement = invited_statement.where(
            AssessmentParticipantModel.run_id == run_id
        )
    try:
        with get_session_for_tenant(tenant_id) as db:
            if run_id is not None and db.scalar(
                select(AssessmentRunModel.id)
                .where(AssessmentRunModel.organization_id == tenant_id)
                .where(AssessmentRunModel.id == run_id)
            ) is None:
                raise CohortReportRunNotFoundError("assessment run not found")
            source_rows = db.execute(statement).all()
            invited = db.execute(invited_statement).scalar_one()
            run_ids = list(
                db.scalars(
                    select(AssessmentRunModel.id)
                    .where(AssessmentRunModel.organization_id == tenant_id)
                    .order_by(AssessmentRunModel.created_at, AssessmentRunModel.id)
                )
            )
    except (SQLAlchemyError, TenantRoutingError) as exc:
        raise CohortReportUnavailableError(
            "cohort report data store is unavailable"
        ) from exc

    participant_rows: list[CohortParticipantRow] = []
    for source in source_rows:
        scored = score_publication(score_available=source.dimension_scores is not None).score_available
        if source.status == "scored" and not scored:
            raise CohortReportStateError("cohort report cannot serve a scored session without a current score")
        if source.policy_type != "object":
            raise CohortReportStateError("cohort report contains invalid session policy")
        if source.attempt_index_type in _JSON_BOOLEAN_TYPES:
            raise CohortReportStateError(
                "cohort report contains invalid participant metadata"
            )
        policy = {field: getattr(source, field) for field in _POLICY_FIELDS}
        dimension_scores = (
            _dimension_scores(source.dimension_scores)
            if scored and not is_retired_score(source.scoring_protocol)
            else {}
        )
        participant_rows.append(
            CohortParticipantRow(
                session_id=str(source.id),
                participant_id=_optional_policy_text(
                    policy,
                    "assessment_participant_id",
                ),
                attempt_group_id=_optional_policy_text(policy, "attempt_group_id"),
                attempt_index=_optional_attempt_index(policy),
                attempt_role=_optional_policy_text(policy, "attempt_role"),
                status="scored" if scored else source.status,
                unit=_role_context_value(policy, "unit"),
                role=_role_context_value(policy, "role"),
                dimension_scores=dimension_scores,
                run_id=source.run_id,
                scoring_protocol=source.scoring_protocol,
            )
        )
    return participant_rows, invited, run_ids


def load_cohort_participant_rows(
    tenant_id: str,
) -> tuple[CohortParticipantRow, ...]:
    participant_rows, _, _ = _load_cohort_data(tenant_id)
    return tuple(participant_rows)


def _breakdowns(
    aggregates: list[CohortGroupAggregate],
    disclosed_keys: set[str],
) -> list[CohortGroupBreakdown]:
    breakdowns: list[CohortGroupBreakdown] = []
    for aggregate in aggregates:
        if aggregate.key not in disclosed_keys:
            breakdowns.append(
                CohortGroupBreakdown(key=aggregate.key, suppressed=True)
            )
            continue
        if not aggregate.dimension_distributions:
            raise CohortReportStateError(
                "cohort report cannot serve a scored group without dimension scores"
            )
        breakdowns.append(
            CohortGroupBreakdown(
                key=aggregate.key,
                suppressed=False,
                scored_participant_count=aggregate.scored_participant_count,
                dimension_averages={
                    dimension: _distribution_average(distribution)
                    for dimension, distribution in aggregate.dimension_distributions.items()
                },
                dimension_distributions={
                    dimension: {
                        f"score_{score}": count
                        for score, count in distribution.items()
                    }
                    for dimension, distribution in aggregate.dimension_distributions.items()
                },
                dimension_spreads={
                    dimension: {"min": spread[0], "max": spread[1]}
                    for dimension, spread in aggregate.dimension_spreads.items()
                },
                dimension_scored_counts=aggregate.dimension_scored_counts,
                deliverable_quality_bands=aggregate.band_counts,
            )
        )
    return breakdowns


_GroupId = tuple[str | None, Literal["unit", "role", "total"], str]
_TOTAL_KEY = ""


def _disclosed_groups(
    rows: list[CohortParticipantRow],
    run_ids: Sequence[str],
) -> set[_GroupId]:
    """Groups every cohort report may disclose, across all scopes at once.

    Guarantee: no sum or difference of published aggregates gives the scores
    or bands of a population of 1 to 4 scored people. A population is the set
    of people that unit, role, run and scope membership can single out. Per-
    value counts (score buckets, bands) inside a published population of 5 or
    more are published by design, even when a count is 1 to 4. Population
    sizes (funnel stages, n) are not protected values.

    A reader can add and subtract any published aggregate: units, roles and
    the all-units total, in the tenant-wide report and in every run report.
    Each scored person carries one signature per attribute: the published
    aggregates of that attribute that count the person. Bands count every
    scored person; a dimension counts the people scored on it. Any sum or
    difference weighs all people with one signature alike, so the population
    it covers is a union of signature classes. Each class holds 0 or at least
    REPORTING_FLOOR people, so that population is 0 or at least 5 people.

    Candidates at the floor are added in a fixed order, and one that would
    leave a smaller class stays suppressed. A subset of a safe family is safe,
    so the result is maximal for that order. Runs come oldest first, then the
    tenant-wide scope; in each scope units, then roles, then the total, which
    carries band counts only.

    Each request computes disclosure from current data. A new score can change
    what any report discloses, including an older run's report when the score
    is in that run. Responses already downloaded cannot be withdrawn, so the
    guarantee covers responses computed from the same data.
    """
    for attempts in _attempts_by_person(rows).values():
        # A person is one vector of values only if every scope sees the same
        # final attempt; next attempts copy their run (assessment_runs_attempts.py).
        if len({row.run_id for row in attempts}) > 1:
            raise CohortReportStateError(
                "cohort report contains an attempt group across runs"
            )
    candidates: list[tuple[_GroupId, list[tuple[str, frozenset[str]]]]] = []
    for scope in (*run_ids, None):
        scored = {
            person: _final_attempt(attempts)
            for person, attempts in _attempts_by_person(
                [row for row in rows if scope is None or row.run_id == scope]
            ).items()
            if _person_is_scored(attempts)
        }
        for field in ("unit", "role", "total"):
            members: dict[str, list[str]] = {}
            for person, row in scored.items():
                key = _TOTAL_KEY if field == "total" else getattr(row, field)
                members.setdefault(key, []).append(person)
            for key in sorted(members):
                people = members[key]
                if len(people) < REPORTING_FLOOR:
                    continue
                aggregates = [("band", frozenset(people))]
                if field != "total":
                    dimensions = {
                        dimension
                        for person in people
                        for dimension in scored[person].dimension_scores
                    }
                    aggregates.extend(
                        (
                            dimension,
                            frozenset(
                                person
                                for person in people
                                if dimension in scored[person].dimension_scores
                            ),
                        )
                        for dimension in sorted(dimensions)
                    )
                candidates.append(((scope, field, key), aggregates))

    signatures: dict[tuple[str, str], frozenset[int]] = {}
    disclosed: set[_GroupId] = set()
    for index, (group_id, aggregates) in enumerate(candidates):
        trial = dict(signatures)
        for attribute, holders in aggregates:
            for person in holders:
                trial[(attribute, person)] = trial.get(
                    (attribute, person), frozenset()
                ) | {index}
        classes = Counter(
            (attribute, signature) for (attribute, _), signature in trial.items()
        )
        if min(classes.values()) >= REPORTING_FLOOR:
            signatures = trial
            disclosed.add(group_id)
    return disclosed


def build_cohort_report(
    tenant_id: str,
    run_id: str | None = None,
) -> CohortReportReadModel:
    participant_rows, invited, run_ids = _load_cohort_data(tenant_id, run_id)
    return assemble_cohort_report(
        participant_rows,
        run_ids=run_ids,
        run_id=run_id,
        invited=invited,
    )


def assemble_cohort_report(
    rows: list[CohortParticipantRow],
    *,
    run_ids: Sequence[str],
    run_id: str | None,
    invited: int,
) -> CohortReportReadModel:
    """Report for one scope from every tenant row; ``run_id=None`` is tenant-wide.

    A session with a retired current score stays in the started and submitted counts and is
    left out of every score number in every scope; the response counts those sessions (L541).
    """
    participant_rows = [
        row for row in rows if run_id is None or row.run_id == run_id
    ]
    if any(row.status == "scored" and not row.dimension_scores and row.score_status is None for row in rows):
        raise CohortReportStateError(
            "cohort report cannot serve a current score without dimensions"
        )
    disclosed = _disclosed_groups(rows, run_ids)
    attempts_by_person = _attempts_by_person(participant_rows)
    funnel = CohortFunnel(
        invited=invited,
        started=sum(
            any(row.status in _STARTED_STATUSES for row in attempts)
            for attempts in attempts_by_person.values()
        ),
        submitted=sum(
            _person_is_submitted(attempts)
            for attempts in attempts_by_person.values()
        ),
        scored=sum(
            _person_is_scored(attempts)
            for attempts in attempts_by_person.values()
        ),
    )
    scored_bands = [
        _final_attempt(attempts).deliverable_quality_band
        for attempts in attempts_by_person.values()
        if _person_is_scored(attempts)
    ]
    response = CohortReportResponse(
        funnel=funnel,
        retired_score_excluded_count=sum(row.score_status is not None for row in participant_rows),
        deliverable_quality_bands=(
            band_counts(scored_bands)
            if (run_id, "total", _TOTAL_KEY) in disclosed
            else None
        ),
        by_unit=_breakdowns(
            aggregate_cohort_groups(participant_rows, group_field="unit"),
            {key for scope, field, key in disclosed if scope == run_id and field == "unit"},
        ),
        by_role=_breakdowns(
            aggregate_cohort_groups(participant_rows, group_field="role"),
            {key for scope, field, key in disclosed if scope == run_id and field == "role"},
        ),
    )
    return CohortReportReadModel(
        response=response,
        participant_rows=tuple(participant_rows),
    )
