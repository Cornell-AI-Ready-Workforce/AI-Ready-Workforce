"""The AI Fluency Scorer report that a steps_v1 score job serves once (L501-L508).

Each scored dimension shows its level as "N/5" (L502) and the card writer B lines.
The overall "N/5" is the mean of the 4 levels with halves rounded up (L508). A unit that
scores a subset of the 4 (L760) shows its cards with no overall and no top tip. Task 1
keeps the LIVE bonus reminder variant (L507); Task 2 shows no bonus line (L506) and an
Adaptive Flexibility card with the L505 change line, up to 2 steps that went from no to
yes, and the L533 sentence that names them. A Task-1-only binding has no Adaptive
Flexibility and no bonus (L500). The report lists failed writers and keeps their levels.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from aiw_scoring.engine_api import CardsPayload, step_tiers

from app.schemas.contracts import FeedbackLine, FluencyDimensionSection, Report, ScoreResult
from app.schemas.score_protocols import StepsSessionRecord
from app.schemas.sessions import Session
from app.services.assessment_bonus import STEPS_KEYS, bonus_reminder_variant, steps_levels
from app.services.fluency_framework import FLUENCY_DIMENSIONS, adaptive_flexibility_definition
from app.services.steps_binding import binding_tasks
from app.services.steps_wording import StepsWording

# L505, verbatim.
ROSE = "Your level rose in {count} of 4 dimensions since Task 1."
NO_RISE = "Your levels did not rise since Task 1."
KEPT_TOP = "You kept every dimension at level 5."
AF_STEPS = 2
# L533, verbatim. Each slot takes a step phrase (steps_wording).
ONE_STEP = "In this task you {0}. In Task 1 you did not."
TWO_STEPS = "In this task you {0} and {1}. In Task 1 you did neither."


def overall_out_of_5(score: ScoreResult) -> int | None:
    """L508: the mean of the 4 levels, halves rounded up, in integer arithmetic. None for a subset (L760)."""
    levels = steps_levels(score)
    return (sum(levels.values()) + 2) // 4 if len(levels) == len(STEPS_KEYS) else None


def reminder_variant(score: ScoreResult, *, improvement_bonus: bool, task1_only: bool) -> Literal["improve", "keep"] | None:
    return bonus_reminder_variant(score) if improvement_bonus and not task1_only else None


def task1_only(session: Session) -> bool:
    """L500: a binding with only a Task 1 facts sheet has no Task 2, so no Adaptive Flexibility and no bonus."""
    return binding_tasks(session.instrument_snapshot or {}) == {1}


def steps_reflection_fields(session: Session, report: Report | None, *, improvement_bonus: bool, required: bool) -> dict[str, Any]:
    """The steps_v1 fields of the Task 1 self-reflection status: the L507 reminder and the L508 overall."""
    score = report.score_result if report is not None else None
    return {
        "scoring_protocol": "steps_v1",
        "bonus_reminder_variant": reminder_variant(score, improvement_bonus=True, task1_only=task1_only(session))
        if score is not None and improvement_bonus else None,
        "overall_score_out_of_5": overall_out_of_5(score) if score is not None and not required else None,
    }


def af_line(prior: dict[str, int], levels: dict[str, int]) -> str:
    if set(prior.values()) == set(levels.values()) == {5}:
        return KEPT_TOP
    count = sum(levels[key] > prior[key] for key in STEPS_KEYS)
    return ROSE.format(count=count) if count else NO_RISE


def af_steps(
    prior: StepsSessionRecord, record: StepsSessionRecord, rubric: Any, wording: StepsWording
) -> list[dict[str, str]]:
    """L505: up to 2 steps that were no in Task 1 and yes in Task 2, by plain question.

    Hardest first by the rubric's own tiers, as its counts rank them: hard, then the rest of
    medium_or_hard, then easy. Rubric order breaks ties. Gates have no tier and are left out.
    The score job refuses a Task 1 record of another rubric (steps_task1_rubric_mismatch).
    L534: a new step whose stronger nested step is also new is left out, and the next new step
    fills its slot. ``wording`` is the session's step wording (steps_wording), so unit pairs nest too.
    """
    tiers = step_tiers(rubric)
    before: dict[str, Mapping[str, str]] = {dim: row.item_statuses for dim, row in prior.dimensions.items()}
    after: dict[str, Mapping[str, str]] = {dim: row.item_statuses for dim, row in record.dimensions.items()}
    rose = [step for step, (dim, _) in tiers.items() if before[dim].get(step) == "no" and after[dim].get(step) == "yes"]
    rose = [step for step in rose if wording.nested_in.get(step) not in rose]
    rose = sorted(rose, key=lambda step: (tiers[step][1] != "hard", tiers[step][1] not in ("medium", "hard")))[:AF_STEPS]
    return [{"step_id": step, "name": wording.questions[step]} for step in rose]


def af_steps_line(steps: list[dict[str, str]], wording: StepsWording) -> str | None:
    """L533: the sentence that names the af_steps rows in the person's voice; None with no step."""
    phrases = [wording.phrases[step["step_id"]] for step in steps]
    if not phrases:
        return None
    return (ONE_STEP if len(phrases) == 1 else TWO_STEPS).format(*phrases)


def _top_tip(score: ScoreResult, cards: CardsPayload | None, task: int) -> str | None:
    """The Task 1 top-tip dimension. L760: a subset report is its cards alone, so it has no top tip."""
    full = len(steps_levels(score)) == len(STEPS_KEYS)
    return cards.top_tip if task == 1 and cards is not None and full else None


def _sections(score: ScoreResult, cards: CardsPayload | None, prior: dict[str, int] | None, task: int) -> list[dict]:
    levels, tip = steps_levels(score), _top_tip(score, cards, task)
    sections = []
    for dim in FLUENCY_DIMENSIONS:
        if dim.key not in levels:
            continue
        card = cards.cards[dim.key] if cards is not None else None
        did_well = [
            FeedbackLine(move_id=None, line=row.line, quote=row.quote, observation=None, why=row.why,
                         try_message=None, is_top_tip=False, line_id=row.step_id)
            for row in (card.did_well if card is not None else ())
        ]
        step = card.next_step if card is not None else None
        improve = [] if step is None else [
            FeedbackLine(move_id=None, line=step.line, quote=step.quote, observation=None, why=step.why,
                         try_message=step.try_message, line_id=step.step_id,
                         is_top_tip=task == 1 and tip == dim.key)
        ]
        sections.append(FluencyDimensionSection(
            key=dim.key, label=dim.label, definition=dim.definition, subtitle=dim.subtitle,
            score=levels[dim.key] / 5, score_out_of_5=levels[dim.key],
            prior_attempt_score=prior[dim.key] / 5 if prior is not None else None,
            did_well=did_well, improve=improve,
        ).model_dump(mode="json"))
    return sections


def _text(debrief: dict[str, Any]) -> str:
    """The plain receipt of what the person saw: the overall level (none for a subset, L760), each dimension,
    then Adaptive Flexibility."""
    overall = debrief["overall_score_out_of_5"]
    lines = [] if overall is None else [f"Overall: {overall}"]
    lines += [f"{section['label']}: {section['score_out_of_5']}" for section in debrief["fluency_sections"]]
    if debrief["top_tip"] is not None:
        lines.append("Top tip: " + debrief["top_tip"]["line"])
    for section in debrief["fluency_sections"]:
        lines.append(section["label"])
        for key, heading in (("did_well", "Did well"), ("improve", "Improve")):
            if section[key]:
                lines.append(heading)
            for line in section[key]:
                lines.append(line["line"])
                if line["quote"]:
                    lines.append('"' + line["quote"] + '"')
                lines.append(line["why"])
                if line["try_message"]:
                    lines.append('"' + line["try_message"] + '"')
    if debrief["adaptive_flexibility_v3"] is not None:
        lines.append("Adaptive Flexibility: " + debrief["adaptive_flexibility_v3"]["af_line"])
        if debrief["adaptive_flexibility_v3"]["steps_line"] is not None:
            lines.append(debrief["adaptive_flexibility_v3"]["steps_line"])
    return "\n".join(lines)


def steps_content(
    score: ScoreResult,
    cards: CardsPayload | None,
    *,
    task: int,
    prior: StepsSessionRecord | None,
    rubric: Any,
    feedback_condition: str,
    improvement_bonus: bool,
    task1_only: bool,
    wording: StepsWording,
) -> dict[str, Any]:
    """The served content {"text", "debrief"} of a steps_v1 report. ``cards`` is None after a
    card writer failure. ``prior`` is the served Task 1 record of a Task 2 report. ``rubric`` is
    the session binding's rubric; it gives the Adaptive Flexibility step tiers. ``wording`` is the
    session's step wording (steps_wording); it names and phrases the Adaptive Flexibility steps."""
    if not isinstance(score.session_record, StepsSessionRecord):
        raise ValueError("steps_score_record_required")
    if (task == 2) != (prior is not None):
        raise ValueError("steps_prior_record_required")
    prior_levels: dict[str, int] | None = (
        {key: prior.dimensions[key].level for key in STEPS_KEYS} if prior is not None else None)
    tip = _top_tip(score, cards, task)
    top = cards.cards[tip].next_step if cards is not None and tip else None
    adaptive = None
    if prior is not None and prior_levels is not None:
        dim = next(dim for dim in FLUENCY_DIMENSIONS if dim.key == "adaptive_flexibility")
        steps = af_steps(prior, score.session_record, rubric, wording)
        adaptive = dict(status="ready", af_line=af_line(prior_levels, steps_levels(score)), level_status="not_applicable",
                        definition=adaptive_flexibility_definition(feedback_condition), subtitle=dim.subtitle,
                        steps=steps, steps_line=af_steps_line(steps, wording))
    status = "ok"
    if cards is None or cards.failure_code:
        status = "failed"
    elif any(card.rewritten for card in cards.cards.values()):
        status = "rewritten"
    check: dict[str, Any] = {"status": status}
    if cards and cards.failed_dimensions:
        check["failed_dimensions"] = list(cards.failed_dimensions)
    debrief = dict(
        scoring_protocol="steps_v1",
        bonus_reminder_variant=reminder_variant(score, improvement_bonus=improvement_bonus, task1_only=task1_only)
        if task == 1 else None,
        overall_score=score.overall_score,
        overall_score_out_of_5=overall_out_of_5(score),
        fluency_sections=_sections(score, cards, prior_levels, task),
        summary_strip=None,
        card_check=check,
        top_tip={"line": top.line} if top is not None else None,
        adaptive_flexibility_v3=adaptive,
    )
    return {"text": _text(debrief), "debrief": debrief}
