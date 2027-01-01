"""Card writer B (draft 13; L483, L503): one writer per dimension and one batch review.

write_cards builds one data block per scored dimension (the 4, or a unit's subset, L760)
from one SessionScore before any call. The writers and the single review of eligible drafts
use the engine transport and call policy (_Cell: retries, rate limits, route fallback,
fatal 401, 403 and TLS). A card
whose answer fails a check gets one rewrite with CARD_REWRITE_REQUEST. The writer never
fills a line in code or returns a partial payload. In parallel, a run stop takes priority,
then unexpected exceptions, then failed calls, then failed checks. Ties follow session
order. Serial writing stops at the first failure. A dimension with no did-well step and
no next step makes no call. The payload holds no tier, certainty or
confidence; the overall score (L501, L508) and the LIVE frame copy are the caller's. One log
line gives the share of the prompt's limits that the 4 cards meet (owner pick G3 C), counts
only.
"""

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Literal

from aiw_scoring.cards_b_checks import answer_json, check_names, validate_answer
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
from aiw_scoring.cards_review import DISCLOSURES, make_review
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


@dataclass(frozen=True)
class _Request:
    dimension: str
    model: str
    reasoning_effort: str
    schema_name: str = SCHEMA_NAME


class _CardCell(_Cell):
    """The engine call policy with the card body (LIVE request shape, schema name and effort)."""

    def body(self, messages, nonce):
        return {
            "model": self.request.model,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": self.request.schema_name, "schema": self.schema, "strict": True
                },
            },
            "reasoning_effort": self.request.reasoning_effort,
            "metadata": {"nonce": nonce},
        }

    def finish(self, row, accepted):
        dim = self.request.dimension
        control = self.control
        row["result"] = "accepted" if accepted is not None else "failed"
        if accepted is None and control.cancelled.is_set():
            # As engine_runner _Cell.run: a stop of the run (a fatal 401, 403 or TLS failure
            # in any dimension, or the circuit breaker) outranks a failed check.
            row["errors"] = [*row["errors"], {"field": "$run", "error": control.reason}]
            self.keep(row)
            raise CardsError(f"cards_call_failed:{dim}:{control.reason}")
        self.keep(row)
        if accepted is not None:
            return accepted
        if row["validation"] == "failed":
            failures = _failed_checks(row)
            names = failures[0]["error"] if dim == "review" else ",".join(check_names(failures))
            raise CardsError(f"cards_check_failed:{dim}:{names}")
        raise CardsError(f"cards_call_failed:{dim}:{_failure(row, self.budget, control)}")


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
    ``reasoning_effort`` is the card call effort the caller chooses. ``jitter`` and
    ``jitter_seed`` follow score_session (engine_score.jitter_sources). With max_workers > 1
    the dimensions run at the same time, so ``transport``, ``sleep`` and ``record`` must be
    thread-safe. ``record`` receives each call row (no prompt or answer text).
    ``observe_call`` receives dimension, stage and nonce before each send. The single
    report review uses "review" as both dimension and stage. Observer errors propagate.

    Error codes: cards_binding_required, cards_argument_invalid, cards_cell_missing:<dim>,
    cards_level_invalid:<dim>, cards_evidence_invalid, cards_evidence_duplicate,
    cards_feedback_labels_invalid, cards_feedback_labels_invalid:<key>,
    cards_feedback_label_invalid:<key>, cards_final_files_mismatch, cards_final_file_missing,
    cards_packet_invalid, cards_packet_duplicate_act, cards_packet_body_kind, cards_facts_invalid,
    cards_id_collision, cards_cell_invalid, cards_step_act_unknown, cards_question_missing,
    cards_check_failed:<dim>:<checks>, cards_call_failed:<dim>:<failure>.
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
        )
        for dim in order
    }
    control = RunControl()

    protected = partial(protected_match, **feedback_protection(facts, rubric=rubric))

    def check_card(content, block, check):
        answer, failures = validate_answer(content, block, check, changes, protected=protected)
        return (None if failures else answer), failures

    def run(dim):
        block = data[dim]
        if not block["did_well_steps"] and block["next_step"] is None:
            return _card(
                dim,
                block["level"],
                {"card": {"did_well": [], "next_step": None}, "review_conflicts": []},
                False,
                [],
            )
        prompt = make_prompt(block, prompts, writing_standard)

        def validate(content):
            return check_card(content, block, prompt["validate"])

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
        row, content, accepted = cell.call(
            "initial", [system, {"role": "user", "content": prompt["user"]}]
        )
        first, rewritten = [], False
        if accepted is None and row["validation"] == "failed" and not control.cancelled.is_set():
            first, rewritten = list(_failed_checks(row)), True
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
            row, content, accepted = cell.call(
                "rewrite", [system, {"role": "user", "content": user}]
            )
        return _card(dim, block["level"], cell.finish(row, accepted), rewritten, first)

    futures = None if max_workers == 1 else run_parallel(run, order, max_workers)
    if futures is not None:
        errors = [exc for dim in order if (exc := futures[dim].exception()) is not None]
        if control.cancelled.is_set():
            for error in errors:
                if isinstance(error, CardsError) and str(error).endswith(f":{control.reason}"):
                    raise error
        # The job can retry a failed call. A failed check must not hide that opportunity,
        # and a retry must not hide an exception from the caller or writer.
        first_call = None
        for error in errors:
            code = str(error).partition(":")[0] if isinstance(error, CardsError) else None
            if code == "cards_call_failed":
                first_call = first_call or error
            elif code != "cards_check_failed":
                raise error
        if first_call is not None:
            raise first_call
    cards = {dim: run(dim) if futures is None else futures[dim].result() for dim in order}
    review = make_review(
        cards, data, facts, evidence, rubric, prompts, writing_standard, check_card, changes=changes
    )
    priority = None
    if review is not None:
        review_call = _CardCell(
            _Request("review", model, reasoning_effort, "feedback_assistant_review"),
            review["schema"],
            transport,
            AttemptBudget(),
            control,
            sleep,
            jitters[order[0]],
            review["validate"],
            record,
            observe_call,
        )
        row, _, accepted = review_call.call("review", [
            {"role": "system", "content": review["system"]},
            {"role": "user", "content": review["user"]},
        ])
        cards, priority = review_call.finish(row, accepted)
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
    faults = {
        dim: next_steps[dim] in {
            row.step_id for row in card_steps(session.cells[dim], rubric.tiers) if row.tier is None
        }
        for dim in order
    }
    tip = top_tip({dim: data[dim]["level"] for dim in order}, next_steps, faults)
    if priority and next_steps.get("diligence") not in DISCLOSURES:
        tip = next(dim for dim, step in next_steps.items() if step == priority)
    return CardsPayload(version=DATA_VERSION, cards=cards, top_tip=tip)
