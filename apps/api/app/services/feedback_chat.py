"""Between-task feedback discussion, isolated from scoring and the workspace AI."""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
import json
import logging
from time import perf_counter
from typing import Literal
from dataclasses import dataclass, field
from copy import deepcopy
import re
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select, func

from app.services.candidate_session_access import require_candidate_session_accessible
from app.db.router import get_session_for_tenant
from app.events import content_reference
from app.events.registry import build_stream_events
from app.models.events import EventLogModel
from app.models.entities import FeedbackChatMessageModel
from app.models.jobs import JobRunModel
from app.models.model_calls import LLMCallRecordModel
from app.providers import get_assistant_provider
from app.providers.contracts import QuickRetryPolicy
from app.providers.llm_call_context import LLMCallContext
from app.providers.model_catalog import default_model_for_agent
from app.schemas.feedback_chat import FeedbackChatAvailability, FeedbackChatExchange, FeedbackChatState
from app.schemas.score_protocols import ScoringProtocolRetiredError, StepsSessionRecord
from app.services.feedback_assistant import (EvidenceRef, Tip, valid_ref, evidence_texts, fact_texts, quote_texts,
    validate_and_repair_tips, render_prompt, feedback_response_schema, replace_source_titles)
from app.services.candidate_feedback_safety import quote_is_admissible
from app.services.feedback_prompts import STEPS_CHAT_VERSION
from app.services.feedback_prose import log_plain_language, balanced_quote_spans, without_quote_spans, verified_quote_spans, without_hidden_markup
from app.services.feedback_instances import first_served_feedback
from app.services.feedback_chat_gates import (_chat_task, _closed, _conflict, _lock_open, _lock_purged, _purged,
    _served_payload, _task_two_launched)
from app.services.feedback_chat_record import _session_record
from app.services.feedback_chat_messages import _public_message
from app.services.job_defaults import JOB_MAX_ATTEMPTS
from app.services.job_errors import job_error_code
from app.repositories.runtime import scoring_repository, session_repository
from app.repositories.session_reads import get_session_access, lock_session

logger = logging.getLogger(__name__)
CHAT_TIMEOUT_SECONDS = 240
CHAT_MAX_REPLY_CALLS = 2
CHAT_MAX_TIP_CALLS = 5  # check, repair, post-repair check and one medium recheck at each check (L138/L235)
CHAT_PENDING_LEASE_SECONDS = CHAT_TIMEOUT_SECONDS * (CHAT_MAX_REPLY_CALLS + CHAT_MAX_TIP_CALLS) + 15
CHAT_REPAIR_CHECK_TEXTS = {
    "quote_without_ref": "A double-quoted span in your answer has no matching entry in evidence_refs, or is not an exact span that you can see in the evidence. Copy the span without change from the evidence and cite it in evidence_refs, or remove the quotation marks and say it in your own words.",
    "evidence_ref_invalid": "An entry in evidence_refs does not match its source: its exact_span is not in the text of its source_id. Copy the span without change, or remove that entry and its quotation marks.",
    "quote_inadmissible": "A double-quoted span holds an email address or a URL. Choose a span without them.",
    "unknown_move_id": "A move id in your answer is not in moves. Use only move_id values from moves.",
    "suggestion_move_unknown": "suggestion.move_id is not in moves. Use a move_id from moves, or leave suggestion null.",
    "own_text_empty": "Your answer has no words of your own outside the quotes. Answer the question in your own words and use quotes only to support it.",
    "own_text_no_words": "Your answer has no words of your own outside the quotes. Answer the question in your own words and use quotes only to support it.",
    "repeats_card_line": "Your answer repeats a card line as the whole answer. Answer the question in your own words.",
    "invalid_json": "Your output did not match the schema. Answer with one JSON object that matches the schema.",
}
# Owner pick (mock-up 6b). 40 full-length (8,000-character) messages add about 80k tokens to the chat prompt.
CHAT_MAX_CANDIDATE_MESSAGES = 40
SUGGESTION_CHIPS = (
    "What can I try to score better next time?",
    "Why did I lose points on [dimension]?",
    "Help me understand this feedback",
)
SINGLE_FIRST_PROMPT = "What can I do better next time I work with AI?"
SCOPE_SENTENCE = "I can only discuss your feedback here."  # WS22-S wording: from log L119
LABEL_FLAG_ACK = "This case is ambiguous and has been flagged to the research team."  # L93, L112: a full sentence the person reads
FACT_FLAG_ACK = "This has been flagged to the research team."
CHAT_REQUEST = 'Answer the current question about this feedback. The question follows as JSON with its id, role and text. Answer with one JSON object that matches the schema.'

# Same rule as the frontend sanitizer: a span stays on one line, holds no other quote mark, and a straight mark
# next to a letter or digit opens or closes nothing.
_EXAMPLE_REQUEST = re.compile(
    r"\b(?:(?:an|one|another)\s+example|example\s+(?:message|prompt))\b"
    r"|^(?!\s*(?:why|did|was|were)\b).*\b(?:better|good|stronger)\s+(?:prompt|message|wording|phrasing)\b"
    r"|\bhow\s+(?:should|could|can|would|do)\s+I\s+(?:phrase|word|ask|write|say)\b"
    r"|\bwhat\s+(?:should|could)\s+I\s+have\s+(?:asked|said|written|sent|told)\b"
    r"|\bwhat\s+(?:(?:should|could|can|would|do)\s+I|to)\s+(?:write|say|ask|send|tell)\s+"
    r"(?:to\s+)?(?:the\s+|my\s+|an\s+)?(?:AI|assistant)\b"
    r"|\bwhat\s+(?:message|prompt)\s+(?:should|could|can|would|do)\s+I\b", re.I)
_EXAMPLE_OPT_OUT = re.compile(
    r"(?:^|[.!?;]\s*)no\s+examples?\b(?!\s+(?:in|on|for|under|of|was|were|is|are|here)\b)"
    r"|\b(?:explain|answer|reply|just)\b[^.?!]*\bwithout\s+(?:an?\s+|any\s+)?examples?\b"
    r"|\b(?:do\s+not|don['’]?t)\s+(?:want|need|give|show|provide|include|write|send)\s+"
    r"(?:me\s+)?(?:an?\s+|any\s+)?examples?\b(?!\s+of\b)", re.I)



class ChatTip(Tip):
    move_id: str = Field(description='The move the example earns.')
    kind: Literal["message", "action"] = Field(description='message for an example message; action for one thing to do in the workspace.')
    message: str | None = Field(description="For kind message: one or two sentences, each of at most 20 words, that the person could send to the AI next time, at a point where the move's rule would be met. Null for kind action.")
    action: str | None = Field(description='For kind action: one short sentence on what to do in the workspace. Null for kind message.')
    priority_reason: str = Field(min_length=1, description='One sentence on why this move matters here, from the card line the question is about, or from the move rule.')


class ChatEvidenceRef(EvidenceRef):
    source_id: str = Field(description='The id of the text the span comes from: a message_id, a revision_id, a source_id, the slot_id of a final document, card:<line_id> for a served card line, or tip:<line_id> for a served example message.')


class ChatReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str = Field(min_length=1, description="The reply the person reads. Every double-quoted span in it is an exact span from the evidence or the person's chat and has an entry in evidence_refs.")
    evidence_refs: list[ChatEvidenceRef] = Field(description='One entry for every double-quoted span in answer and for every fact stated from a message, revision, source, document or card, with claim_field "answer".')
    flagged_move_id: str | None = Field(description='The move concerned. Set for move_label and for a source_fact about a move. Null otherwise.')
    move_ids: list[str] = Field(description='The moves the answer is about. Empty when none.')
    branch: Literal["off_topic", "reflection_request", "missing_evidence", "in_scope"] = Field(description='off_topic, reflection_request, missing_evidence or in_scope, the first that fits.')
    suggestion: ChatTip | None = Field(description='Null, or one tip, when the person asked for an example message.')
    review_kind: Literal["move_label", "source_fact"] | None = Field(description='move_label when the person disputes a label and one of their task messages or edits could meet the rule; source_fact when a source contradicts a card line; null otherwise.')


@dataclass
class ChatResult:
    text: str = ""
    status: str = "failed"
    failure_code: str | None = None
    reply: ChatReply | None = None
    quoted_spans: list[dict] = field(default_factory=list)
    example_omitted: bool = False


@dataclass(frozen=True)
class ChatCheckFailure:
    check: str
    failure_code: str
    span: str | None = None


def build_chat_prompt(served_text: str, record, history: list[dict]) -> str:
    from app.services.steps_chat import steps_reader_input

    bundle = _validated_chat_bundle(record)
    evidence = record.get("scoring_evidence", {})
    data = steps_reader_input(bundle, served_text, record.get("cards", {}))
    for message in data["messages"]:
        if message["role"] != "candidate":
            continue
        if message["message_id"] in evidence["setup_prompt_ids"]:
            message["window"] = "setup"
        elif message["message_id"] in evidence["later_prompt_ids"]:
            message["window"] = "later"
    data["history"] = [{key: message[key] for key in ("id", "role", "text")} for message in history[:-1]]
    question = {key: history[-1][key] for key in ("id", "role", "text")} if history else None
    return render_prompt("", data, CHAT_REQUEST + "\n" + json.dumps(question, ensure_ascii=False))


def _chat_evidence(bundle, history):
    evidence = deepcopy(bundle)
    evidence["messages"] += [dict(message_id=message["id"], role=message["role"], body=message["text"])
                             for message in history if message["role"] == "candidate"]
    return evidence


def _verified_quote_spans(text, bundle):
    return verified_quote_spans(text, fact_texts(bundle).values())


def _own_text(text, spans):
    return without_quote_spans(text, spans)


def generate_reply(prompt, *, tenant_id, session_id, call_id, provider, bundle, history, reasoning_effort="medium"):
    from litellm.exceptions import Timeout
    from app.services.steps_chat_prompt import chat_system_message

    question = history[-1]["text"]
    context = LLMCallContext(tenant_id=tenant_id, session_id=str(session_id), job_id=str(call_id), purpose="feedback_assistant_chat")
    for reply_call in range(CHAT_MAX_REPLY_CALLS):
        try:
            if reply_call == 0:
                schema = feedback_response_schema(ChatReply, bundle)
                system = chat_system_message(bundle)
            output = provider.evaluate_structured(prompt, context=context,
                response_schema=schema, reasoning_effort=reasoning_effort, system_message=system,
                retry_policy=QuickRetryPolicy(max_attempts=CHAT_MAX_REPLY_CALLS if reply_call == 0 else 1))
        except Exception as exc:
            logger.warning("feedback_chat_failure error_type=%s", type(exc).__name__)
            code = "timeout" if isinstance(exc, (TimeoutError, Timeout)) else "provider_error"
            if reply_call:
                logger.info("feedback_chat_repair_result outcome=failed check=none reply_id=%s", call_id)
            return ChatResult(failure_code=code)
        checked = _check_reply(output.content, bundle=bundle, history=history, call_id=call_id)
        if isinstance(checked, ChatReply):
            reply = checked
            if reply_call:
                logger.info("feedback_chat_repair_result outcome=delivered check=none reply_id=%s", call_id)
            break
        if reply_call or output.attempts >= CHAT_MAX_REPLY_CALLS:
            if reply_call:
                logger.info("feedback_chat_repair_result outcome=failed check=%s reply_id=%s", checked.check, call_id)
            return ChatResult(failure_code=checked.failure_code)
        logger.info("feedback_chat_repair_started check=%s reply_id=%s", checked.check, call_id)
        prompt += ("\n# Prior answer\n" + output.content
            + "\n# Repair\nYour last answer failed this check: " + CHAT_REPAIR_CHECK_TEXTS[checked.check]
            + (f'\nThe quote that failed: "{checked.span}"' if checked.span is not None else "")
            + "\nWrite the complete answer again with this fixed. Keep everything else that was right.")
    if reply.branch == "off_topic":
        return ChatResult(text=SCOPE_SENTENCE, status="delivered")
    own = _own_text(reply.answer, _verified_quote_spans(reply.answer, _chat_evidence(bundle, history)))
    regex_requested = bool(_EXAMPLE_REQUEST.search(question)) and not _EXAMPLE_OPT_OUT.search(question)
    model_suggested = reply.suggestion is not None
    if regex_requested != model_suggested:
        logger.info("feedback_chat_example_request_disagreement regex_requested=%d model_suggested=%d",
                    regex_requested, model_suggested)
    example_omitted = False
    replacement_counts = [0]
    if reply.suggestion:
        try:
            tips, _ = validate_and_repair_tips([reply.suggestion], bundle, provider, context, [])
        except Exception as error:
            # L140: the answer stands alone, so any failure in the example path omits the example.
            logger.warning("feedback_chat_example_failed error_type=%s", type(error).__name__)
            tips = []
        if not tips:
            example_omitted = True
            reply.suggestion = None
        else:
            tip = tips[0]
            for name in ("message", "action"):
                value = getattr(tip, name)
                if value is not None:
                    setattr(tip, name, replace_source_titles(value, bundle["sources"], counts=replacement_counts))
            reply.suggestion = ChatTip.model_validate(tip.model_dump())
            if tip.move_id not in reply.move_ids:
                reply.move_ids.append(tip.move_id)
    reply.answer = replace_source_titles(reply.answer, bundle["sources"], counts=replacement_counts)
    spans = balanced_quote_spans(reply.answer)
    if reply.suggestion:
        tip = reply.suggestion
        reply.answer += "\n" + ('"' + tip.message + '"' if tip.message else tip.action)
    count = len(own.split())
    bullets = len(re.findall(r"(?m)^\s*(?:[-*]|\d+[.)])\s", own))
    if count > 80 or bullets > 2:
        logger.info("feedback_chat_length_overrun words=%d bullets=%d", count, bullets)
    if replacement_counts[0]:
        logger.info("feedback_source_title_replaced purpose=%s count=%d", context.purpose, replacement_counts[0])
    return ChatResult(text=reply.answer, status="delivered", reply=reply, quoted_spans=spans, example_omitted=example_omitted)


def _check_reply(content, *, bundle, history, call_id) -> ChatReply | ChatCheckFailure:
    try:
        reply = ChatReply.model_validate_json(content)
    except (ValidationError, ValueError, TypeError):
        logger.warning("feedback_chat_check_failed failure_code=invalid_output check=invalid_json reply_id=%s", call_id)
        return ChatCheckFailure("invalid_json", "invalid_output")
    if reply.branch == "off_topic":
        return reply
    evidence = _chat_evidence(bundle, history)
    moves = {move["move_id"]: move for move in bundle["moves"]}
    if not set(reply.move_ids) <= moves.keys():
        logger.warning("feedback_chat_check_failed failure_code=invalid_reference check=unknown_move_id reply_id=%s", call_id)
        return ChatCheckFailure("unknown_move_id", "invalid_reference")
    reply.move_ids = list(dict.fromkeys(reply.move_ids))
    own = _own_text(reply.answer, _verified_quote_spans(reply.answer, evidence))
    if not own.strip():
        logger.warning("feedback_chat_check_failed failure_code=filtered check=own_text_empty reply_id=%s", call_id)
        return ChatCheckFailure("own_text_empty", "filtered")
    spans = balanced_quote_spans(reply.answer)
    if not any(character.isalnum() for character in without_hidden_markup(_own_text(reply.answer, spans))):
        logger.warning("feedback_chat_check_failed failure_code=filtered check=own_text_no_words reply_id=%s", call_id)
        return ChatCheckFailure("own_text_no_words", "filtered")
    quoted = [reply.answer[span["start"] + 1:span["end"] - 1] for span in spans]
    quote_sources = quote_texts(evidence)
    quote_sources.update({key: text for key, (text, kind) in evidence_texts(evidence).items()
                          if kind in {"served_card", "served_tip"}})
    kept_refs = []
    for ref in reply.evidence_refs:
        if valid_ref(ref, evidence, fact=True):
            kept_refs.append(ref)
        elif ref.exact_span and ref.exact_span in quoted and ref.exact_span in quote_sources.get(ref.source_id, ""):
            kept_refs.append(ref)
        elif not valid_ref(ref, evidence):
            logger.warning("feedback_chat_check_failed failure_code=invalid_reference check=evidence_ref_invalid reply_id=%s", call_id)
            return ChatCheckFailure("evidence_ref_invalid", "invalid_reference", ref.exact_span)
    reply.evidence_refs = kept_refs
    for quote in quoted:
        if not quote_is_admissible(quote):
            logger.warning("feedback_chat_check_failed failure_code=invalid_reference check=quote_inadmissible reply_id=%s", call_id)
            return ChatCheckFailure("quote_inadmissible", "invalid_reference", quote)
    for quote in quoted:
        if not any(ref.exact_span == quote for ref in reply.evidence_refs):
            logger.warning("feedback_chat_check_failed failure_code=invalid_reference check=quote_without_ref reply_id=%s", call_id)
            return ChatCheckFailure("quote_without_ref", "invalid_reference", quote)
    flag_failure_code = None
    if reply.review_kind:
        move_id = reply.flagged_move_id
        if move_id not in moves or not reply.evidence_refs:
            flag_failure_code = "invalid_reference"
        elif reply.review_kind == "move_label" and (moves[move_id]["made"] or
                not any(ref.exact_span in quoted and valid_ref(ref, bundle, candidate=True) for ref in reply.evidence_refs)):
            flag_failure_code = "invalid_reference"
        elif reply.review_kind == "source_fact" and not any(
                evidence_texts(bundle).get(ref.source_id, (None, None))[1] == "source" and ref.exact_span in quoted
                for ref in reply.evidence_refs):
            flag_failure_code = "invalid_reference"
        if flag_failure_code is None and move_id is not None and move_id not in reply.move_ids:
            reply.move_ids.append(move_id)
    elif reply.flagged_move_id is not None:
        flag_failure_code = "invalid_reference"
    if flag_failure_code:
        logger.warning("feedback_chat_flag_dropped failure_code=%s review_kind=%s reply_id=%s",
                       flag_failure_code, reply.review_kind, call_id)
        reply.review_kind = None
        reply.flagged_move_id = None
    cards = bundle.get("served_feedback") or {}
    if any(line.get("line") and line["line"].strip() == reply.answer.strip() for card in cards.get("cards", {}).values()
           for line in card.get("did_well", []) + card.get("improve", [])):
        logger.warning("feedback_chat_check_failed failure_code=filtered check=repeats_card_line reply_id=%s", call_id)
        return ChatCheckFailure("repeats_card_line", "filtered")
    if reply.suggestion and reply.suggestion.move_id not in moves:
        logger.warning("feedback_chat_check_failed failure_code=invalid_reference check=suggestion_move_unknown reply_id=%s", call_id)
        return ChatCheckFailure("suggestion_move_unknown", "invalid_reference")
    return reply


def _validated_chat_bundle(record):
    bundle = record.get("feedback_bundle")
    if not isinstance(bundle, dict) or bundle.get("version") != STEPS_CHAT_VERSION:
        raise ValueError("feedback_chat_bundle_unavailable")
    return bundle


def availability(session) -> FeedbackChatAvailability | None:
    if session.policy.get("feedback_condition") != "ai_feedback_chat" or not _chat_task(session):
        return None
    with get_session_for_tenant(session.tenant_id) as db:
        opened = db.scalar(select(EventLogModel.id).where(EventLogModel.tenant_id == session.tenant_id,
            EventLogModel.session_id == str(session.id), EventLogModel.event_type == "feedback_chat_opened").limit(1)) is not None
        served = _served_payload(db, session.id, session.tenant_id)
        blocked = _closed(db, session.id, session.tenant_id) or _task_two_launched(db, session.id, session.tenant_id)
    if served is None:
        return FeedbackChatAvailability(available=False, opened=opened)
    if served.get("score_run_id") is None:
        raise ValueError("feedback_chat_served_run_unknown")
    # The score read opens its own connection; it runs after the tenant session closes.
    # L539: a retired served row raises ScoringProtocolRetiredError here.
    score = scoring_repository.get_score_for_run(session.id, served["score_run_id"])
    ready = score is not None and isinstance(score.session_record, StepsSessionRecord)
    return FeedbackChatAvailability(available=ready and not blocked, opened=opened)


def _access(session_id, tenant_id, candidate_id):
    session = get_session_access(session_id)
    if session is None or session.tenant_id != tenant_id or session.candidate_id != candidate_id:
        raise HTTPException(404, "assessment session not found")
    require_candidate_session_accessible(session)
    if session.policy.get("feedback_condition") != "ai_feedback_chat":
        raise _conflict("feedback_chat_not_in_arm")
    if not _chat_task(session):
        raise _conflict("feedback_chat_not_task_1")
    served = first_served_feedback(tenant_id=tenant_id, session_id=session_id)
    if served is None:
        raise _conflict("feedback_chat_feedback_not_served")
    try:
        record = _session_record(session_id, tenant_id=tenant_id, served=served)
    except ValueError as error:
        raise _conflict(str(error)) from None
    if record is None:
        raise _conflict("feedback_chat_session_record_unavailable")
    try:
        _validated_chat_bundle(record)
    except ValueError:
        raise _conflict("feedback_chat_bundle_unavailable") from None
    return session, served, record


def _append_locked(db, session_id, tenant_id, event_type, payload):
    # WS22: duplicate the append allocation here because launch and chat content
    # must commit in the caller's transaction, under the same session row lock.
    event = build_stream_events([{"event_type": event_type, "payload": payload}], producer="session_lifecycle")[0]
    position = db.scalar(select(func.max(EventLogModel.stream_position)).where(
        EventLogModel.session_id == str(session_id), EventLogModel.tenant_id == tenant_id)) or 0
    db.add(EventLogModel(id=str(uuid4()), tenant_id=tenant_id, session_id=str(session_id), event_type=event_type,
        payload=event.payload, created_at=event.occurred_at, occurred_at=event.occurred_at, stream_position=position + 1,
        schema_version=event.schema_version, event_schema_version=event.event_schema_version,
        actor=event.actor.value, producer=event.producer, trust_class=event.trust_class.value,
        producer_event_id=event.producer_event_id))
    db.flush()


def close_chat(session_id, *, db, tenant_id):
    session = lock_session(db, tenant_id, session_id)
    if session is None:
        raise RuntimeError("feedback_session_unavailable")
    if session.policy.get("feedback_condition") == "ai_feedback_chat" and not _closed(db, session_id, tenant_id):
        db.flush()
        _append_locked(db, session_id, tenant_id, "feedback_chat_closed", {})
        _expire_pending(db, session_id, tenant_id, all_pending=True)


def _message_payload(message):
    return {"message_id": message.id, "status": message.status, "llm_call_id": message.llm_call_id,
            "content_ref": content_reference(store="feedback_chat_messages", key=message.id, field="text", body=message.text)}


def _expire_pending(db, session_id, tenant_id, *, all_pending=False):
    message, job = FeedbackChatMessageModel, JobRunModel
    terminal = select(job.id).where(job.tenant_id == tenant_id, job.job_type == "feedback_chat_reply",
        job.target_id == str(session_id), job.idempotency_key == message.id,
        job.status.in_(("completed", "failed_permanent"))).exists()
    rows = db.execute(select(message, terminal).where(message.tenant_id == tenant_id,
        message.session_id == str(session_id), message.status == "pending")).all()
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=CHAT_PENDING_LEASE_SECONDS)
    for row, terminal_job in rows:
        failure_code = "closed" if all_pending else "job_failed" if terminal_job else "timeout" if row.created_at < cutoff else None
        if failure_code:
            row.status = "failed"
            _append_locked(db, session_id, tenant_id, "feedback_chat_reply_failed", {**_message_payload(row), "failure_code": failure_code})


def _history(db, session_id, tenant_id):
    return list(db.scalars(select(FeedbackChatMessageModel).where(FeedbackChatMessageModel.tenant_id == tenant_id,
        FeedbackChatMessageModel.session_id == str(session_id)).order_by(FeedbackChatMessageModel.created_at, FeedbackChatMessageModel.id)))


def read_chat(*, session_id, tenant_id, candidate_id):
    session, _, record = _access(session_id, tenant_id, candidate_id)
    with get_session_for_tenant(tenant_id) as db:
        _lock_open(db, session_id, tenant_id)
        opened = db.scalar(select(EventLogModel.id).where(EventLogModel.tenant_id == tenant_id,
            EventLogModel.session_id == str(session_id), EventLogModel.event_type == "feedback_chat_opened").limit(1))
        if opened is None:
            _append_locked(db, session_id, tenant_id, "feedback_chat_opened", {})
        _expire_pending(db, session_id, tenant_id)
        rows = _history(db, session_id, tenant_id)
        sent = sum(row.role == "candidate" for row in rows)
        evidence = _chat_evidence(_validated_chat_bundle(record), [{"id": row.id, "role": row.role, "text": row.text} for row in rows if row.status == "delivered"])
        messages = [_public_message(row, _verified_quote_spans(row.text, evidence) if row.role == "assistant" and row.status == "delivered" else [])
                    for row in rows]
        db.commit()
    return FeedbackChatState(available=True, opened=True, messages=messages, suggestion_chips=([SINGLE_FIRST_PROMPT, *SUGGESTION_CHIPS[1:]]
                             if session.policy.get("attempt_role") == "single" else list(SUGGESTION_CHIPS)),
                             candidate_message_count=sent, candidate_message_limit=CHAT_MAX_CANDIDATE_MESSAGES)


def read_chat_transcript(*, session_id, tenant_id):
    """Staff read of the stored transcript: tenant-scoped, no arm or closure gate, no event written."""
    session = session_repository.get_session(session_id)
    if session is None or session.tenant_id != tenant_id:
        raise HTTPException(404, "assessment session not found")
    state = availability(session)
    with get_session_for_tenant(tenant_id) as db:
        rows = _history(db, session_id, tenant_id)
    return FeedbackChatState(available=bool(state and state.available), opened=bool(state and state.opened),
                             messages=[_public_message(row) for row in rows], suggestion_chips=[],
                             candidate_message_count=sum(row.role == "candidate" for row in rows),
                             candidate_message_limit=CHAT_MAX_CANDIDATE_MESSAGES)


def submit_message(*, session_id, tenant_id, candidate_id, text):
    _access(session_id, tenant_id, candidate_id)
    with get_session_for_tenant(tenant_id) as db:
        _lock_open(db, session_id, tenant_id)
        _expire_pending(db, session_id, tenant_id)
        history = _history(db, session_id, tenant_id)
        if any(row.status == "pending" for row in history):
            raise _conflict("feedback_chat_reply_pending")
        if sum(row.role == "candidate" for row in history) >= CHAT_MAX_CANDIDATE_MESSAGES:
            raise _conflict("feedback_chat_turn_limit")
        now = datetime.now(timezone.utc)
        user = FeedbackChatMessageModel(id=str(uuid4()), tenant_id=tenant_id, session_id=str(session_id), role="candidate",
            text=text, status="delivered", created_at=now, llm_call_id=None)
        reply = FeedbackChatMessageModel(id=str(uuid4()), tenant_id=tenant_id, session_id=str(session_id), role="assistant",
            text="", status="pending", created_at=now + timedelta(microseconds=1), llm_call_id=None)
        db.add_all([user, reply])
        _append_locked(db, session_id, tenant_id, "feedback_chat_message_submitted", _message_payload(user))
        db.add(JobRunModel(id=str(uuid4()), tenant_id=tenant_id, created_by=candidate_id,
            job_type="feedback_chat_reply", target_type="session", target_id=str(session_id), status="pending",
            request_payload={"session_id": str(session_id), "reply_id": reply.id, "message_id": user.id},
            result_payload=None, error_code=None, error_detail=None, attempt_count=0,
            # Model failures end the reply here; a job retry would repeat the model and double the wait.
            max_attempts=JOB_MAX_ATTEMPTS["feedback_chat_reply"], idempotency_scope=f"{tenant_id}:feedback_chat_reply", idempotency_key=reply.id,
            created_at=now, updated_at=now, started_at=None, completed_at=None, next_attempt_at=now,
            lease_owner=None, lease_expires_at=None))
        result = FeedbackChatExchange(message=_public_message(user), reply=_public_message(reply))
        db.commit()
    return result


def _reply_inputs(db, *, session_id, tenant_id, message_id):
    # The session row lock keeps a purge out until the caller closes db, before the model call.
    if _lock_purged(db, session_id, tenant_id):
        raise _purged()
    served = first_served_feedback(tenant_id=tenant_id, session_id=session_id, db=db)
    try:
        record = _session_record(session_id, tenant_id=tenant_id, served=served)
    except ValueError as error:
        # The read fails before any model call: report it as the open path (_access) does, with its code in the log.
        logger.warning("feedback_chat_record_unavailable error_code=%s", job_error_code(error))
        raise ValueError("feedback_chat_bundle_unavailable") from None
    history = _history(db, session_id, tenant_id)
    message = next(row for row in history if row.id == message_id and row.role == "candidate")
    delivered_history = [{"id": row.id, "role": row.role, "text": row.text} for row in history
                         if row.status == "delivered" and row.created_at <= message.created_at]
    prompt = build_chat_prompt(served[1]["text"], record, delivered_history)
    bundle = deepcopy(_validated_chat_bundle(record))
    bundle["served_feedback"] = {"text": served[1]["text"], "cards": record.get("cards", {})}
    return prompt, bundle, delivered_history


def deliver_pending_reply(job):
    started_at = datetime.now(timezone.utc)
    tenant_id, reply_id = job.tenant_id, job.request_payload["reply_id"]
    with get_session_for_tenant(tenant_id) as db:
        reply = db.scalar(select(FeedbackChatMessageModel).where(FeedbackChatMessageModel.id == reply_id,
            FeedbackChatMessageModel.tenant_id == tenant_id))
        if reply is None:
            raise RuntimeError("feedback_chat_reply_not_found")
        if reply.status != "pending":
            return {"status": "skipped", "reason": "not_pending"}
        session_id = reply.session_id
        queue_wait_ms = max(0, round((started_at - reply.created_at).total_seconds() * 1000))
    model_ms = 0
    try:
        with get_session_for_tenant(tenant_id) as db:
            prompt, bundle, delivered_history = _reply_inputs(db, session_id=session_id, tenant_id=tenant_id,
                message_id=job.request_payload["message_id"])
        provider = get_assistant_provider(tenant_id=tenant_id, model_override=default_model_for_agent("feedback_chat"),
            max_retries=0, request_timeout_seconds=CHAT_TIMEOUT_SECONDS)
        model_started = perf_counter()
        try:
            generated = generate_reply(prompt, tenant_id=tenant_id, session_id=session_id, call_id=reply_id,
                                       provider=provider, bundle=bundle, history=delivered_history)
        finally:
            model_ms = max(0, round((perf_counter() - model_started) * 1000))
    except ScoringProtocolRetiredError:
        raise  # L539: the reply job fails with the protocol in its error; the reply never reaches the model.
    except Exception as exc:
        logger.warning("feedback_chat_failure error_type=%s", type(exc).__name__)
        code = "feedback_chat_bundle_unavailable" if isinstance(exc, ValueError) and str(exc) == "feedback_chat_bundle_unavailable" else "provider_error"
        generated = ChatResult(failure_code=code)
    reply_text, reply_status, failure_code = generated.text, generated.status, generated.failure_code
    with get_session_for_tenant(tenant_id) as db:
        purged = _lock_purged(db, session_id, tenant_id)
        reply = db.scalar(select(FeedbackChatMessageModel).where(FeedbackChatMessageModel.id == reply_id,
            FeedbackChatMessageModel.tenant_id == tenant_id))
        if reply is None:
            raise RuntimeError("feedback_chat_reply_not_found")
        if reply.status != "pending":
            return {"status": "skipped", "reason": "not_pending"}
        # Keep the session-before-job lock order used by worker finalization.
        current_job = db.scalar(select(JobRunModel).where(JobRunModel.id == job.id,
            JobRunModel.tenant_id == tenant_id).with_for_update())
        if (current_job is None or current_job.attempt_count != job.attempt_count
                or current_job.lease_owner != job.lease_owner or current_job.status not in {"pending", "running"}):
            return {"status": "skipped", "reason": "superseded"}
        if _closed(db, session_id, tenant_id) or _task_two_launched(db, session_id, tenant_id):
            reply_text, reply_status, failure_code = "", "failed", "closed"
        if purged:  # The purge committed during the model call; store no text, as the purged input read fails.
            reply_text, reply_status, failure_code = "", "failed", "provider_error"
        if reply_status == "delivered" and generated.reply and generated.reply.review_kind:
            try:
                with db.begin_nested():
                    _append_locked(db, session_id, tenant_id, "feedback_chat_label_flagged",
                                   {"message_id": job.request_payload["message_id"], "move_id": generated.reply.flagged_move_id,
                                    "plan_item_id": None, "review_kind": generated.reply.review_kind})
                reply_text += "\n" + (LABEL_FLAG_ACK if generated.reply.review_kind == "move_label" else FACT_FLAG_ACK)
            except Exception as error:
                logger.warning("feedback_chat_flag_failed error_type=%s", type(error).__name__)
                reply_text, reply_status, failure_code = "", "failed", "flag_persistence"
        reply.text, reply.status = reply_text, reply_status
        if reply_status == "delivered":
            log_plain_language([(reply_text, 25)], purpose="feedback_assistant_chat")
        reply.llm_call_id = db.scalar(select(LLMCallRecordModel.id).where(LLMCallRecordModel.tenant_id == tenant_id,
            LLMCallRecordModel.job_id == reply_id, LLMCallRecordModel.purpose == "feedback_assistant_chat").order_by(LLMCallRecordModel.created_at.desc()).limit(1))
        result = {"status": reply_status, "queue_wait_ms": queue_wait_ms, "model_ms": model_ms}
        payload = {**_message_payload(reply), "queue_wait_ms": queue_wait_ms, "model_ms": model_ms}
        if reply_status == "failed":
            payload["failure_code"] = result["failure_code"] = failure_code
        else:
            payload["move_ids"] = generated.reply.move_ids if generated.reply else []
            payload["example_omitted"] = result["example_omitted"] = generated.example_omitted
        _append_locked(db, session_id, tenant_id, "feedback_chat_reply_delivered" if reply_status == "delivered" else "feedback_chat_reply_failed", payload)
        db.commit()
    return result
