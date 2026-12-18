"""The steps_v1 improvement bonus rule and the run CSV cells that follow it.

steps_v1 (L497) is earned when the mean of the 4 AI Fluency Scorer levels is higher on Task 2, or
both tasks have every level at 5. The run CSV (L498) keeps task1_overall_shown and
task2_overall_shown empty for steps_v1, and adds scoring_protocol and a level column per
task and dimension. A retired row (L539) keeps its scoring_protocol cell, leaves its level
cells empty and sets its group's bonus_status to scoring_protocol_retired.
"""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from app.repositories.runtime import scoring_repository
from app.schemas.assessments import AssessmentParticipant
from app.schemas.contracts import AssessmentRunDashboard, ScoreResult
from app.schemas.score_protocols import SCORING_PROTOCOL_RETIRED, StepsDimension, StepsSessionRecord
from app.schemas.score_protocols import is_retired_protocol
from app.services.score_switch_bonus import original_bonus_scores, promoted_bonus_status

STEPS_KEYS: tuple[StepsDimension, ...] = ("delegation", "description", "discernment", "diligence")
STEPS_LEVEL_COLUMNS = [f"task{index}_{key}_level" for index in (1, 2) for key in STEPS_KEYS]


def steps_levels(score: ScoreResult) -> dict[str, int]:
    """The level of each dimension the record scored, in STEPS_KEYS order: the 4, or a unit's subset (L760)."""
    record = score.session_record
    if not isinstance(record, StepsSessionRecord):
        raise ValueError("steps_score_record_required")
    return {key: record.dimensions[key].level for key in STEPS_KEYS if key in record.dimensions}


def bonus_reminder_variant(score: ScoreResult) -> Literal["improve", "keep"]:
    # Under L497 only a person with every level at 5 earns the bonus without a rise.
    return "keep" if set(steps_levels(score).values()) == {5} else "improve"


def improvement_bonus_earned(first: ScoreResult, second: ScoreResult) -> bool:
    before, after = sum(steps_levels(first).values()), sum(steps_levels(second).values())
    return after > before or before == after == 5 * len(STEPS_KEYS)


def _bonus_cells(scores: dict[int, ScoreResult | None], retired: set[int]) -> dict[str, str]:
    bonus_status = ""
    for index in (1, 2):
        score = scores[index]
        if index in retired:
            bonus_status = bonus_status or SCORING_PROTOCOL_RETIRED
        elif score is None:
            bonus_status = bonus_status or f"pending_task{index}"
        elif any(score.dimension_scores.get(key) is None for key in STEPS_KEYS):
            bonus_status = bonus_status or f"incomplete_task{index}"
    if not bonus_status:
        first, second = scores[1], scores[2]
        assert first is not None and second is not None
        bonus_status = "improved" if improvement_bonus_earned(first, second) else "not_improved"
    return {
        "task1_overall_5dim": "",
        "task2_overall_5dim": "",
        "task1_overall_shown": "",
        "task2_overall_shown": "",
        "bonus_status": bonus_status,
    }


def export_cells(
    dashboard: AssessmentRunDashboard, *, tenant_id: str,
) -> dict[UUID, dict[str, str]]:
    """The scoring_protocol, steps_v1 level and (with the bonus) bonus cells of each participant row.

    A participant without a session, or a revoked one, has no score. The level and bonus
    cells belong to the attempt group, so both rows of a group show both tasks.
    """
    participants = dashboard.participants
    improvement_bonus = dashboard.run.policy.improvement_bonus
    live = {participant.id: participant.session_id for participant in participants
            if participant.session_id is not None and participant.status != "revoked"}
    summaries = scoring_repository.get_reports(set(live.values()), tenant_id=tenant_id) if live else {}
    original = original_bonus_scores(tenant_id, live.values()) if improvement_bonus and live else {}
    protocols: dict[UUID, str] = {}
    scores: dict[UUID, ScoreResult | None] = {}
    retired: set[UUID] = set()
    groups: dict[UUID, dict[int, AssessmentParticipant]] = {}
    for participant in participants:
        session_id = live.get(participant.id)
        summary = summaries.get(session_id) if session_id is not None else None
        protocols[participant.id] = summary.score_result.scoring_protocol if summary is not None else ""
        if summary is not None and summary.score_result.retired:
            retired.add(participant.id)
        report = (
            scoring_repository.get_report(session_id)
            if session_id is not None and summary is not None and participant.id not in retired else None
        )
        scores[participant.id] = report.score_result if report is not None else None
        groups.setdefault(participant.attempt_group_id or participant.id, {})[participant.attempt_index or 1] = participant
    group_cells: dict[UUID, dict[str, str]] = {}
    for group_id, attempts in groups.items():
        by_task = {index: scores[attempts[index].id] if index in attempts else None for index in (1, 2)}
        retired_tasks = {index for index, attempt in attempts.items() if attempt.id in retired}
        retired_tasks |= {index for index, attempt in attempts.items()
                          if str(attempt.session_id) in original and is_retired_protocol(original[str(attempt.session_id)][0])}
        cells: dict[str, str] = {}
        for index, score in by_task.items():
            if score is not None:
                cells.update({f"task{index}_{key}_level": str(level) for key, level in steps_levels(score).items()})
        group_cells[group_id] = {**cells, **(_bonus_cells(by_task, retired_tasks) if improvement_bonus else {})}
        if improvement_bonus:
            original_status = promoted_bonus_status(original, {index: live.get(attempt.id)
                                                               for index, attempt in attempts.items()})
            if original_status is not None:
                group_cells[group_id]["bonus_status"] = original_status
        if improvement_bonus and len(dashboard.run.attempt_keys) == 1:
            group_cells[group_id]['bonus_status'] = 'not_applicable'
    return {
        participant.id: {
            **group_cells[participant.attempt_group_id or participant.id],
            "scoring_protocol": protocols[participant.id],
        }
        for participant in participants
    }
