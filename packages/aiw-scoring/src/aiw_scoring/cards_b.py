"""Write each scored skill independently, then select the top tip in code.

The engine owns transport retries. Keep checked lines when another line fails.
A missing required tip or malformed answer gets one rewrite.
"""

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Literal

from aiw_scoring.cards_b_checks import answer_json, check_names, checked_lines, merge_lines
from aiw_scoring.cards_b_data import (
    DATA_VERSION,
    card_steps,
    check_evidence,
    check_ids,
    display_facts,
    make_data,
    parse_acts,
    top_tip,
)
from aiw_scoring.cards_b_prompts import CardsError, load_card_prompts, make_prompt, render_prompt
from aiw_scoring.engine_runner import Transport, _Cell, _failure
from aiw_scoring.engine_score import SessionScore, jitter_sources, run_parallel
from aiw_scoring.prompts import calculation_fields
from aiw_scoring.protected_content import feedback_protection, protected_match
from aiw_scoring.rubric import DIMENSIONS
from aiw_scoring.step_scorer_control import RunControl
from aiw_scoring.step_scorer_retry import AttemptBudget

SCHEMA_NAME = "feedback_assistant_cards"
LOG = logging.getLogger(__name__)
# The LIVE sentence split (apps/api feedback_prose.sentences), copied on purpose: the package
# does not import apps/api.
SENTENCE_BREAK = re.compile(r'(?<=[.!?])["\u201d]?\s+(?=["\u201c]?[A-Z])|\n+')
YOU = re.compile(r"\s*You\b")


@dataclass(frozen=True)
class CardLine:
    step_id: str
    act_id: str | None
    line: str
    quote: str | None
    why: str


@dataclass(frozen=True)
class NextStepLine:
    step_id: str
    act_id: str | None
    line: str
    quote: str | None
    why: str
    try_message: str | None


@dataclass(frozen=True)
class FactRef:
    source_id: str
    exact_span: str
    claim_field: str


@dataclass(frozen=True)
class ReviewConflict:
    step_id: str
    claim_field: str
    fact_refs: tuple[FactRef, ...]


@dataclass(frozen=True)
class DimensionCard:
    """One card. ``level`` is the cell level (1 to 5) for the "N/5" chip (L502)."""

    dimension: str
    level: int
    did_well: tuple[CardLine, ...]
    next_step: NextStepLine | None
    review_conflicts: tuple[ReviewConflict, ...]
    rewritten: bool
    first_failed_checks: tuple[str, ...]


@dataclass(frozen=True)
class CardsPayload:
    """The cards in session dimension order (one per scored dimension), and the top-tip
    dimension (None: no tip)."""

    version: str
    cards: dict[str, DimensionCard]
    top_tip: str | None
    failed_dimensions: tuple[str, ...] = ()
    failure_code: Literal[
        "cards_check_failed", "cards_call_failed", "job_runtime_exceeded"
    ] | None = None


@dataclass(frozen=True)
class _Request:
    dimension: str
    model: str
    reasoning_effort: str


class _CardCell(_Cell):
    """The engine call policy with the card body (LIVE request shape, schema name and effort)."""

    def body(self, messages, nonce):
        return {
            "model": self.request.model,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": SCHEMA_NAME, "schema": self.schema, "strict": True},
            },
            "reasoning_effort": self.request.reasoning_effort,
            "metadata": {"nonce": nonce},
        }


def _failed_checks(row):
    if any(entry["field"] == "$response" for entry in row["errors"]):
        return [{"field": "response", "error": "invalid_json_or_shape"}]
    return row["errors"]


def _card(dimension, level, answer, rewritten, first) -> DimensionCard:
    card = answer["card"]
    line = card["next_step"]
    return DimensionCard(
        dimension=dimension,
        level=level,
        did_well=tuple(CardLine(**row) for row in card["did_well"]),
        next_step=None if line is None else NextStepLine(**line),
        review_conflicts=tuple(
            ReviewConflict(
                step_id=row["step_id"],
                claim_field=row["claim_field"],
                fact_refs=tuple(FactRef(**ref) for ref in row["fact_refs"]),
            )
            for row in answer["review_conflicts"]
        ),
        rewritten=rewritten,
        first_failed_checks=check_names(first),
    )


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in SENTENCE_BREAK.split(text.strip()) if part.strip()]


def plain_language(card: DimensionCard) -> tuple[int, int]:
    """Owner pick G3 C: the limits the prompt states, counted on one card, as (within, total).

    Each did-well entry: the line has at most 25 words, starts with "You" and is one
    sentence; the why is one sentence. The next step: the line has at most 20 words and is
    one sentence; the why is one sentence; a try message has one or two sentences, each of
    at most 20 words. Code only counts: no rewrite and no refusal.
    """
    marks = []
    for row in card.did_well:
        marks += [len(row.line.split()) <= 25, bool(YOU.match(row.line))]
        marks += [len(_sentences(row.line)) == 1, len(_sentences(row.why)) == 1]
    step = card.next_step
    if step is not None:
        marks += [len(step.line.split()) <= 20, len(_sentences(step.line)) == 1]
        marks.append(len(_sentences(step.why)) == 1)
        if step.try_message is not None:
            parts = _sentences(step.try_message)
            marks += [1 <= len(parts) <= 2, *(len(part.split()) <= 20 for part in parts)]
    return sum(marks), len(marks)


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def write_cards(
    session: SessionScore,
    *,
    rubric,
    facts: Mapping,
    evidence: Mapping,
    step_questions: Mapping[str, str],
    transport: Transport,
    model: str,
    reasoning_effort: str,
    writing_standard: str,
    card_rewrite_request: str,
    sleep: Callable[[float], object],
    jitter: Callable[[float, float], float] | Literal["low"] | None = None,
    jitter_seed: int | str | None = None,
    max_workers: int = 4,
    panel_study: bool = False,
    last_attempt: bool = False,
    deadline_errors: tuple[type[Exception], ...] = (),
    record: Callable[[dict], object] | None = None,
    observe_call: Callable[[str, str, str], None] | None = None,
) -> CardsPayload:
    """Write the writer B cards of one scored session, one per dimension it scored.

    ``rubric`` is the bound rubric the session was scored with; ``facts`` are the effective
    facts score_session used. ``evidence`` has the fixed S10 shape (check_evidence); each
    final file text comes from the packet body of its final revision. ``step_questions``
    gives each step its package question with replacements from the frozen library
    snapshot and additions from the scenario unit wording (L537).
    ``writing_standard`` and ``card_rewrite_request`` are the LIVE apps/api texts.
    ``panel_study`` comes from the session policy. Only a full first task on the
    Recovery Day Draft 16 binding uses the panel's practice priorities.
    ``reasoning_effort`` is the card call effort the caller chooses. ``jitter`` and
    ``jitter_seed`` follow score_session (engine_score.jitter_sources). With max_workers > 1
    the dimensions run at the same time, so ``transport``, ``sleep`` and ``record`` must be
    thread-safe. ``record`` receives each call row (no prompt or answer text).
    ``observe_call`` receives dimension, stage and nonce before each send.

    On the last job attempt or a caller-specified deadline, keep completed work.
    With no finished writer, a call failure still raises until the last attempt.
    Fatal transport failures always stop the run.

    Error codes: cards_binding_required, cards_argument_invalid, cards_cell_missing:<dim>,
    cards_level_invalid:<dim>, cards_evidence_invalid, cards_evidence_duplicate,
    cards_feedback_labels_invalid, cards_feedback_labels_invalid:<key>,
    cards_feedback_label_invalid:<key>, cards_final_files_mismatch, cards_final_file_missing,
    cards_packet_invalid, cards_packet_duplicate_act, cards_packet_body_kind, cards_facts_invalid,
    cards_id_collision, cards_cell_invalid, cards_step_act_unknown, cards_question_missing,
    cards_call_failed:<dim>:<failure>.
    """
    if rubric.binding is None:
        raise CardsError("cards_binding_required")
    texts = (model, reasoning_effort, writing_standard, card_rewrite_request)
    if not all(_text(value) for value in texts) or type(max_workers) is not int or max_workers < 1:
        raise CardsError("cards_argument_invalid")
    if not isinstance(step_questions, Mapping) or not all(
        isinstance(step, str) and _text(question) for step, question in step_questions.items()
    ):
        raise CardsError("cards_argument_invalid")
    order = list(session.cells)
    if not order or not set(order) <= set(DIMENSIONS):
        raise CardsError("cards_argument_invalid")
    try:
        jitters = jitter_sources(jitter, jitter_seed, order, max_workers)
    except ValueError:
        raise CardsError("cards_argument_invalid") from None
    for dim in order:
        cell = session.cells[dim]
        if cell is None:
            raise CardsError(f"cards_cell_missing:{dim}")
        if type(cell.get("level")) is not int or not 1 <= cell["level"] <= 5:
            raise CardsError(f"cards_level_invalid:{dim}")
    check_evidence(evidence)
    any_time = rubric.description_any_time
    prompts = load_card_prompts(any_time=any_time)
    acts, final_texts, changes = parse_acts(session.packet.text, evidence)
    facts_block = display_facts(facts, evidence, calculation_fields(rubric))
    check_ids(acts, evidence, facts_block)
    binding = rubric.binding.specification
    practice = (
        panel_study
        and session.task == 1
        and len(order) == len(DIMENSIONS)
        and binding["scenario_id"] == "recovery_day"
        and binding["rubric_revision"] == "draft_16"
    )
    data = {
        dim: make_data(
            dim,
            session.cells[dim],
            acts=acts,
            final_texts=final_texts,
            facts_block=facts_block,
            evidence=evidence,
            questions=step_questions,
            rubric=rubric,
            facts=facts,
            practice=practice,
        )
        for dim in order
    }
    levels = {dim: data[dim]["level"] for dim in order}
    planned = {
        dim: block["next_step"]["step_id"] if block["next_step"] else None
        for dim, block in data.items()
    }
    faults = {
        dim: any(row.step_id == planned[dim] and row.tier is None
                 for row in card_steps(session.cells[dim], rubric.tiers))
        for dim in order
    }
    # Prefer a claim check only when Discernment leads. A failed writer can still
    # move the highlight to a different finished card without another call.
    if practice and top_tip(levels, planned, faults, prefer_practice=True) == "discernment":
        block = data["discernment"]
        if planned["discernment"] == "dis_2" and any(
            step["step_id"] == "dis_1" and step["answer"] == "no" for step in block["steps"]
        ):
            block["next_step"] = dict(step_id="dis_1", focus_ref=None)
    control = RunControl()

    protected = partial(protected_match, **feedback_protection(facts, rubric=rubric))

    requested = [dim for dim in order if data[dim]["did_well_steps"] or data[dim]["next_step"]]

    def run(dim):
        block = data[dim]
        prompt = make_prompt(block, prompts, writing_standard)

        reported_omissions = set()

        def validate(content):
            return checked_lines(
                content, block, prompt["validate"], changes, protected, reported_omissions
            )

        cell = _CardCell(
            _Request(dim, model, reasoning_effort),
            prompt["schema"],
            transport,
            AttemptBudget(),
            control,
            sleep,
            jitters[dim],
            validate,
            record,
            observe_call,
        )
        system = {"role": "system", "content": prompt["system"]}
        first = []
        accepted = None
        error = None
        messages = [system, {"role": "user", "content": prompt["user"]}]
        for stage in ("initial", "rewrite"):
            try:
                row, content, answer = cell.call(stage, messages)
            except deadline_errors as exc:
                error = exc
                break
            if row["validation"] == "not_run" or (answer is None and control.cancelled.is_set()):
                if control.cancelled.is_set():
                    row["errors"].append({"field": "$run", "error": control.reason})
                row["result"] = "failed"
                cell.keep(row)
                error = CardsError(f"cards_call_failed:{dim}:{_failure(row, cell.budget, control)}")
                break
            accepted = merge_lines(accepted, answer, block["did_well_steps"])
            if row["validation"] == "passed" or stage == "rewrite":
                row["result"] = "accepted" if answer is not None else "failed"
                cell.keep(row)
                break
            first = list(_failed_checks(row))
            row["result"] = "invalid"
            cell.keep(row)
            inputs = dict(block)
            inputs["failed_checks"] = [
                {"field": entry["field"], "fix": prompts.fixes[entry["error"]]} for entry in first
            ]
            try:
                inputs["previous_answer"] = answer_json(content)
            except ValueError, TypeError:
                pass  # The demo rule: a previous answer that is not JSON is left out.
            user = render_prompt("", inputs, card_rewrite_request)
            messages = [system, {"role": "user", "content": user}]
        if error and max_workers == 1 and not last_attempt and not deadline_errors:
            raise error
        if accepted is None:
            reason = "call" if error else _failed_checks(row)[0]["error"]
            LOG.warning("writer_unusable dimension=%s reason=%s", dim, reason)
        return accepted, first, error

    futures = None if max_workers == 1 else run_parallel(run, requested, max_workers)
    results = {dim: run(dim) if futures is None else futures[dim].result() for dim in requested}
    errors = [error for _, _, error in results.values() if error is not None]
    failed = tuple(dim for dim, (answer, _, _) in results.items() if answer is None)
    all_failed = bool(requested) and len(failed) == len(requested)
    failure_code = "cards_check_failed" if all_failed else None
    if errors:
        if control.cancelled.is_set():
            raise next(error for error in errors if str(error).endswith(f":{control.reason}"))
        deadline = next((error for error in errors if isinstance(error, deadline_errors)), None)
        if not last_attempt and (deadline is None or all_failed):
            raise deadline or errors[0]
        if all_failed:
            failure_code = "job_runtime_exceeded" if deadline else "cards_call_failed"
    cards = {}
    for dim in order:
        answer, first, _ = results.get(dim, (None, [], None))
        empty = {"card": {"did_well": [], "next_step": None}, "review_conflicts": []}
        cards[dim] = _card(dim, data[dim]["level"], answer or empty, bool(first), first)
    # The LIVE log line (apps/api feedback_prose.log_plain_language): one line per session,
    # with the counts of the 4 cards summed.
    counts = [plain_language(cards[dim]) for dim in order]
    within, total = sum(count[0] for count in counts), sum(count[1] for count in counts)
    LOG.info(
        "feedback_plain_language purpose=%s within=%d total=%d share=%.3f target=0.80",
        SCHEMA_NAME,
        within,
        total,
        within / total if total else 1.0,
    )
    next_steps = {
        dim: card.next_step.step_id if card.next_step else None for dim, card in cards.items()
    }
    tip = top_tip(levels, next_steps, faults, prefer_practice=practice)
    return CardsPayload(version=DATA_VERSION, cards=cards, top_tip=tip,
                        failed_dimensions=failed, failure_code=failure_code)
