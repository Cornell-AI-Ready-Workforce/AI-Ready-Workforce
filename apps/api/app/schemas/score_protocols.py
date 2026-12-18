"""Scoring protocol names, score-run modes, the steps_v1 binding and the steps_v1 record.

StepsSessionRecord is the session_record of a steps_v1 score_results row (AI Fluency Scorer).
Its per-dimension names follow the engine output: aiw_scoring engine_score
SessionScore.levels (level, lower_bound) and its derive_score cells (yes,
medium_or_hard, hard, item_statuses, faults, cannot_assess). It holds the 4 dimensions, or the
subset that the session's scoring unit names (L760). The record holds no answer, card or
participant text, and no confidence or certainty.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

if TYPE_CHECKING:
    from app.schemas.contracts import ScoreResult

# The one live protocol (L539). Writes and score-serving responses carry it; a read of a stored row types its
# protocol as str, and the predicate below sorts the row.
ScoringProtocol = Literal["steps_v1"]
LIVE_SCORING_PROTOCOL: ScoringProtocol = "steps_v1"
# The protocol of a stored dump or flow_config that has no scoring_protocol key.
UNSET_SCORING_PROTOCOL = "unset"
SCORING_PROTOCOL_RETIRED = "scoring_protocol_retired"
# A family, bundle or fresh session snapshot without a scoring unit (task_families.scoring_config) is refused.
SCORING_UNIT_REQUIRED = "scoring_unit_required"


class ScoringProtocolRetiredError(RuntimeError):
    """A surface met a stored row of a retired protocol (L539). The API answers 409."""

    def __init__(self, protocol: str) -> None:
        super().__init__(f"{SCORING_PROTOCOL_RETIRED}:{protocol}")
        self.protocol = protocol


def is_retired_protocol(protocol: object) -> bool:
    """L539: every stored protocol other than steps_v1 is retired, a missing one included. Stored rows of a
    retired protocol stay in the database; no code path scores, saves or serves one."""
    return protocol != LIVE_SCORING_PROTOCOL


def is_retired_score(protocol: str | None) -> bool:
    """A scored row of a retired protocol. None is an unscored outer-join row, as under the old IN test."""
    return protocol is not None and is_retired_protocol(protocol)


# The SQL forms of is_retired_protocol over score_results.scoring_protocol, a NOT NULL column. The NULL of an outer
# join without a score row stays NULL, as it did under IN: such a row is neither retired nor live.
def retired_protocol_clause(column: Any) -> Any:
    return column != LIVE_SCORING_PROTOCOL


def retired_protocol_sql(column: str) -> str:
    return f"{column} <> '{LIVE_SCORING_PROTOCOL}'"


def stored_scoring_protocol(payload: Mapping[str, Any]) -> str:
    """The protocol of a stored score payload, or unset when the dump has no key. A null or empty value reads as
    unset too, as it read as the missing-key value before."""
    return payload.get("scoring_protocol") or UNSET_SCORING_PROTOCOL


def frozen_scoring_protocol(flow_config: Any) -> Any:
    """The protocol a session froze in instrument_snapshot.flow_config: unset when the key is missing or null (both
    retired); any other stored value, an empty string included, as stored."""
    flow = flow_config if isinstance(flow_config, Mapping) else {}
    protocol = flow.get("scoring_protocol")
    return UNSET_SCORING_PROTOCOL if protocol is None else protocol


def refuse_retired_protocol(protocol: Any) -> None:
    """Refuse any protocol other than steps_v1. A null value is unset; an empty string prints itself."""
    if is_retired_protocol(protocol):
        raise ScoringProtocolRetiredError(UNSET_SCORING_PROTOCOL if protocol is None else protocol)


# Stored score_runs.mode values. The live scorer writes "live"; "lab_import" marks a score version
# imported from a lab run. "fixture", "replay" and "rescore" are modes of retired scorers (L539).
ScoreRunMode = Literal["live", "fixture", "replay", "rescore", "lab_import"]

StepsDimension = Literal["description", "delegation", "discernment", "diligence"]
STEPS_KEYS: tuple[StepsDimension, ...] = ("delegation", "description", "discernment", "diligence")
STEPS_DIMENSIONS = frozenset(get_args(StepsDimension))

# score_results.confidence and needs_human_review are NOT NULL. A steps_v1 row has no
# model confidence, so it stores these values.
STEPS_CONFIDENCE = 0.0
STEPS_NEEDS_HUMAN_REVIEW = False

Sha256 = Annotated[str, Field(pattern="^[0-9a-f]{64}$")]
Count = Annotated[int, Field(strict=True, ge=0)]
# L537: the scoring unit names the label, <scenario>_v<N>; score_results.rubric_version holds 32 characters.
# A session without a unit scores as recovery_day_v1.
STEPS_VERSION_LABEL_PATTERN = "^[a-z][a-z0-9_]*_v[1-9][0-9]*$"
StepsVersionLabel = Annotated[str, Field(pattern=STEPS_VERSION_LABEL_PATTERN, max_length=32)]
# "not_assessed" (L523): an item or fault that a saved answer from an older prompt cannot hold.
StepsItemStatus = Literal["yes", "no", "not_applicable", "cannot_assess", "not_assessed"]
StepsFaultValue = StrictBool | Literal["cannot_assess", "not_assessed"]


class ScoringBinding(BaseModel):
    """flow_config.scoring_binding: the scenario binding that a steps_v1 family scores with."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1)
    binding_sha256: Sha256
    facts_sha256: Sha256 = Field(
        description='sha256 of the canonical JSON {"task1": <sha256>, "task2": <sha256>} of the two task facts sheets.'
    )


class StepsCannotAssess(BaseModel):
    """One engine cannot_assess row without its free-text ref and note."""

    model_config = ConfigDict(extra="forbid")

    item: str = Field(min_length=1)
    reason: Literal["absent_record", "ai_turn_failed"]


class StepsDimensionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    level: int = Field(strict=True, ge=1, le=5)
    lower_bound: StrictBool
    yes: Count
    medium_or_hard: Count
    hard: Count
    item_statuses: dict[str, StepsItemStatus]
    faults: dict[str, StepsFaultValue]
    cannot_assess: list[StepsCannotAssess]

    @model_validator(mode="after")
    def check_counts(self) -> StepsDimensionRecord:
        # Each hard item is also a medium_or_hard item, and each of those is also a yes item.
        if not self.hard <= self.medium_or_hard <= self.yes:
            raise ValueError("steps_record_counts_invalid")
        return self


class StepsPins(BaseModel):
    model_config = ConfigDict(extra="forbid")

    rubric_sha256: Sha256
    prompt_sha256: Sha256
    levels_table_sha256: Sha256
    binding_sha256: Sha256
    tier_source_sha256: Sha256
    facts_sha256: Sha256 = Field(
        description='sha256 of the canonical JSON {"task1": <sha256>, "task2": <sha256>} of the two task facts sheets. The same value as flow_config.scoring_binding.facts_sha256.'
    )
    # score_results.scorer_version and score_runs.scorer_version hold 32 characters.
    engine_sha: str = Field(pattern="^[0-9a-f]{7,32}$")
    # score_runs.model_id_served holds 128 characters.
    model_route: str = Field(min_length=1, max_length=128)
    reasoning_effort: str = Field(min_length=1)


class StepsSessionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_label: StepsVersionLabel
    order_rule: Literal["cohort_rotation", "hash"]
    dimension_order: list[StepsDimension]
    packet_sha256: Sha256
    entry_sha256: Sha256
    pins: StepsPins
    dimensions: dict[StepsDimension, StepsDimensionRecord]
    # The lab run that produced an imported version (score_runs.mode "lab_import"); None otherwise.
    lab_run_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def check_dimensions(self) -> StepsSessionRecord:
        # The 4 dimensions, or a unit's subset (L760): each scored dimension once, in the order and the records.
        order = self.dimension_order
        if not order or len(order) != len(set(order)) or set(order) != set(self.dimensions):
            raise ValueError("steps_record_dimensions_invalid")
        return self


def steps_scores(record: StepsSessionRecord) -> tuple[dict[str, float], float | None]:
    """The 0-1 scores of a steps_v1 row: each dimension's level / 5, and the mean of the 4 levels / 5.

    A record of fewer than the 4 dimensions has no overall score (L760): None.
    """
    levels = {name: dimension.level for name, dimension in record.dimensions.items()}
    overall = sum(levels.values()) / len(levels) / 5 if set(levels) == STEPS_DIMENSIONS else None
    return {name: level / 5 for name, level in levels.items()}, overall


def check_score_record(result: ScoreResult) -> None:
    """The session_record rule of a ScoreResult.

    L539: a retired protocol raises ScoringProtocolRetiredError, so no code path builds or reads
    a result of a protocol other than steps_v1. A steps_v1 result holds a StepsSessionRecord whose engine_sha is
    its scorer version, the steps confidence and needs_human_review values, and the steps_scores
    of its record.
    """
    refuse_retired_protocol(result.scoring_protocol)
    record = result.session_record
    if (
        not isinstance(record, StepsSessionRecord)
        or result.scorer_version != record.pins.engine_sha
        or result.confidence != STEPS_CONFIDENCE
        or result.needs_human_review is not STEPS_NEEDS_HUMAN_REVIEW
    ):
        raise ValueError("steps_score_record_required")
    dimension_scores, overall_score = steps_scores(record)
    if result.dimension_scores != dimension_scores or result.overall_score != overall_score:
        raise ValueError("steps_score_record_mismatch")
