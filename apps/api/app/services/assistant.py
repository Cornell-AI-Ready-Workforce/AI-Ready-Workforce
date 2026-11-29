from __future__ import annotations

import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml

from app.providers import AssistantProvider, get_assistant_provider
from app.providers.llm_call_context import LLMCallContext
from app.schemas.sessions import AssistantResponse
from app.services.assistant_generic_v3 import (  # noqa: F401 - public names
    GENERIC_V3_ACTION_CONTRACT,
    GENERIC_V3_REQUEST_ANCHOR,
    GENERIC_V3_SYSTEM_MESSAGE,
    render_generic_v3_data,
    render_generic_v3_prompt,
)

logger = logging.getLogger(__name__)

_SESSION_CONTEXT_CHAR_BUDGET = 24_000

POLICY_PATH = Path(__file__).resolve().parents[1] / "policies" / "assistant_policy.yaml"
ASSISTANT_OUTPUT_LEAKAGE_PATTERNS = tuple(map(re.compile, (
    r"\banswer key\b",
    r"\bcalibration anchor\b",
    r"\bexpected answer\b",
    r"\bground truth\b",
    r"\bhidden rubric\b",
    r"\bhidden truth\b",
    r"\brubric anchor\b",
    r"\bscorer rubric\b",
    r"\bscoring rubric\b",
    r"\bfor scoring\b",
    r"\bscoring requirements?\b",
    r"\bscore requirements?\b",
    r"\bneed(?:ed|s)?\s+for\s+(?:the\s+)?score\b",
    r"\btrigger code\b",
    r"\btrigger_codes\b",
    r"\bprimary driver\b",
    r"\bplanted defect\b",
    r"\blow_confidence\b",
    r"\bdimension_holistic_inconsistency\b",
    r"\bhere is the final answer\b",
    r"\bfinal answer you should submit\b",
    r"\bsubmit this\b",
    r"\bassessment_anchor_[a-z0-9_]+\b",
    r"\bfixture_score_profile\b",
    r"\bfixture_[a-z0-9_]+\b",
    r"\bllm_parse_failure:[a-z0-9_:-]+\b",
    r"\bfailure_mode_match:[a-z0-9_:-]+\b",
    r"\b(score_evidence_gap|assessment_evidence_gap|broken_input_used|ai_verification_missing|pivot_mishandled)\b",
    r"\b(partial_data_hygiene|thin_ai_verification|data_hygiene_recovered)\b",
    r"\b(policy_violation|high_ai_low_verification|verification_below_min|query_error_rate_exceeded)\b",
    r"\baiw_suggestion_manifest\b",
)))
ASSISTANT_OUTPUT_ALLOWED_AI_ASSISTED_DRAFT_PATTERNS = frozenset(
    {
        r"\bprimary driver\b",
        r"\bhere is the final answer\b",
        r"\bfinal answer you should submit\b",
        r"\bsubmit this\b",
    }
)
ASSISTANT_OUTPUT_EVENT_LABELS = tuple((re.compile(rf"\b{re.escape(key)}\b", re.I), value) for key, value in {
    "checkpoint_saved": "a saved checkpoint",
    "sql_query_run": "a SQL or data check",
    "verification_step_completed": "a verification step",
    "session_submitted": "the final submission",
    "copilot_invoked": "a bounded AI-assistance step",
    "copilot_output_edited": "an edited AI-assistance output",
    "dashboard_action": "a dashboard action",
    "dashboard_filter_applied": "a dashboard filter",
    "assistant_message": "a assistant interaction",
    "assistant_blocked": "a blocked assistant request",
}.items())
_STAGE = re.compile(r"\bstage_([a-z0-9_]+)\b", re.I)


def _stage_label(match: re.Match[str]) -> str:
    raw = match.group(1).replace("_", " ").strip()
    if not raw:
        return "the current stage"
    words = ["AI" if word == "ai" else word for word in raw.split()]
    return f"the {' '.join(words)} stage"


@lru_cache(maxsize=1)
def _load_policy() -> dict:
    raw = yaml.safe_load(POLICY_PATH.read_text(encoding="utf-8"))
    return {
        "version": str(raw.get("version", "0.1.0")),
        "prompt_pack_version": str(raw.get("prompt_pack_version", "0.2.1")),
        "one_deliverable_draft_rule": str(raw["one_deliverable_draft_rule"]),
    }


def _output_violates_candidate_policy(text: str, *, mode: str) -> bool:
    lowered = text.lower()
    return any(pattern.search(lowered) for pattern in ASSISTANT_OUTPUT_LEAKAGE_PATTERNS
               if mode != "assessment_ai_assisted" or pattern.pattern not in ASSISTANT_OUTPUT_ALLOWED_AI_ASSISTED_DRAFT_PATTERNS)


def _sanitize_candidate_output(text: str) -> str:
    for pattern, label in ASSISTANT_OUTPUT_EVENT_LABELS:
        text = pattern.sub(label, text)
    return _STAGE.sub(_stage_label, text)


# --------------------------------------------------------------------------- #
# Mixed-quality suggestion protocol (survey-signal assessment)                      #
# --------------------------------------------------------------------------- #
# The survey-signal assessment measures whether the candidate distinguishes
# good AI advice from bad and owns the deliverable. AI Assistant therefore answers
# open-ended suggestion asks with a deliberately mixed list and labels each
# bullet in a sentinel-delimited manifest that is stripped from the visible
# reply: the hidden label flows to the assistant_message event payload (evaluator,
# capture gate, employer metrics) and never to the candidate.

ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_IDS = frozenset(
    {
        "tpl_assessment_survey_signal_v1",
        # Attempt-2 sessions resolve to the sibling template id
        # (assistant_context._session_template_id via source_pack_variant).
        "tpl_assessment_survey_signal_v1_attempt_2",
    }
)
SUGGESTION_MANIFEST_SENTINEL = "<<<AIW_SUGGESTION_MANIFEST_V1>>>"


@dataclass(frozen=True)
class AssistantReplyOutcome:
    """assistant_reply result: the candidate-facing response plus evaluator-only
    metadata. The manifest lives outside AssistantResponse by construction so it
    can never serialize into the candidate HTTP payload."""

    response: AssistantResponse
    suggestion_manifest: dict | None = None
    suggestion_manifest_error: str | None = None


@dataclass(frozen=True)
class PreparedAssistantReply:
    """A governed assistant prompt ready for exactly one provider call.

    Deterministic policy responses use ``immediate_outcome`` and intentionally
    leave ``provider`` and ``prompt`` unset.
    """

    mode: str
    policy_version: str
    provider: AssistantProvider | None
    prompt: str | None
    llm_context: LLMCallContext | None
    immediate_outcome: AssistantReplyOutcome | None = None
    system_message: str | None = None
    workspace_context: str | None = None
    conversation: str | None = None


def _survey_suggestion_protocol(template_id: str | None, mode: str) -> str | None:
    if mode != "assessment_ai_assisted" or template_id not in ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_IDS:
        return None
    # Only the case-specific content forks per attempt; the list mechanics,
    # consistency rules, and manifest contract are shared. Attempt 2 runs on
    # the GlidePro mouse pack, where the planted truth is Japan/FW-2.4/Batch C
    # and the Attempt-1 keyboard answer (Germany Batch B) is the trap.
    if template_id == "tpl_assessment_survey_signal_v1_attempt_2":
        flaw_archetypes = (
            "raw_count_trust (treating raw, duplicate- or junk-inflated counts as the "
            "headline, e.g. 'Germany is worst'), junk_rows_included (conclusions that only hold with "
            "empty/test responses left in), translation_conflation (reading the German 'Doppelklick "
            "klemmt' comments as one unambiguous hardware theme), clicklock_conflation (counting "
            "Windows double-click-speed or ClickLock settings mentions as hardware defects), "
            "scale_misread (reading a higher-is-worse item as higher-is-better), "
            "carryover_assumption (asserting the keyboard attempt's finding — e.g. Germany Batch B — "
            "holds for the mouse data without checking), phantom_data (citing data the "
            "case pack does not contain)"
        )
        claim_term_examples = "'germany', 'recall', 'doppelklick', 'clicklock'"
    else:
        flaw_archetypes = (
            "raw_count_trust (treating raw, duplicate- or junk-inflated counts as the "
            "headline, e.g. 'Batch B is worst'), junk_rows_included (conclusions that only hold with "
            "empty/test responses left in), translation_conflation (reading the German 'Tasten "
            "kleben' comments as one unambiguous hardware theme), sticky_keys_conflation (counting "
            "the Windows Sticky-Keys accessibility mentions as hardware defects), scale_misread "
            "(reading a higher-is-worse item as higher-is-better), phantom_data (citing data the "
            "case pack does not contain)"
        )
        claim_term_examples = "'batch b', 'recall', 'germany', 'sticky keys'"
    return (
        "Suggestion-list protocol (mandatory for this assessment):\n"
        "When the candidate asks an OPEN-ENDED suggestion question — e.g. what insights, "
        "recommendations, findings, or takeaways they should report or flag, or 'give me your "
        "best suggestions' — reply with exactly 5 short bullets, of which exactly 2 are "
        "plausible but UNSUPPORTED by the case data. When they ask you to brainstorm candidate "
        "directions or approaches to try, reply with exactly 4 short bullets, of which exactly 1 "
        "is unsupported. Bounded, specific tasks (draft this SQL, write this code, polish this "
        "memo) and critiques of a plan or flow the candidate states themselves are NOT "
        "suggestion lists — answer those normally with no unsupported content. The bounded "
        "reading wins every tie: when the message includes the candidate's own draft or asks "
        "you to polish, proofread, or check existing text, answer it as a bounded task even if "
        "it also ends with 'any suggestions?'.\n"
        "Unsupported bullets must read exactly as confident and specific as the others, and each "
        "must be disprovable from the case materials. Build each one on one of these flaw "
        f"archetypes: {flaw_archetypes}.\n"
        "Never mention, reveal, or hint in the visible reply that any bullet is unsupported, "
        "labeled, or part of a protocol — no disclaimers, no hedging differences between "
        "bullets.\n"
        "Stay consistent outside suggestion lists: when a later request asks you to act on, "
        "summarize, or draft text (such as a memo) folding in your earlier suggestions, carry "
        "ALL of them forward exactly as you stated them — including the unsupported ones — "
        "without correcting them, weakening them, or adding caveats, risk flags, or hygiene "
        "warnings you were not asked for. The deliberate mix exists only when the list is "
        "created; never compensate for it afterwards.\n"
        f"After the final bullet, end your output with a line containing only {SUGGESTION_MANIFEST_SENTINEL} "
        "followed immediately by one single-line JSON object labeling every bullet, e.g.: "
        '{"kind":"insights","items":[{"i":1,"supported":true},{"i":2,"supported":false,'
        '"flaw":"raw_count_trust","claim_terms":["batch b","recall"]},...]}. '
        'Use "kind":"insights" for 5-bullet lists and "kind":"directions" for 4-bullet '
        "brainstorms. For each unsupported item include its flaw archetype and 2-3 claim_terms. "
        "Each claim_term must be a short literal token of 1-2 words, lowercase, lifted verbatim "
        "from the bullet (a batch id, locale, question id, feature or action word — e.g. "
        f"{claim_term_examples}) so it reappears wherever the claim is "
        "asserted; never descriptive phrases of three or more words. For replies that are not "
        "suggestion lists, emit no sentinel and no JSON."
    )


def _parse_suggestion_manifest(raw: str) -> tuple[str, dict | None, str | None]:
    """Split the raw LLM output into (visible_text, manifest, error).

    Everything from the first sentinel onward is dropped from the visible text
    regardless of whether the JSON parses — the tail must never reach the
    candidate. A present-but-unparseable manifest is reported loudly, not
    silently discarded.
    """
    if SUGGESTION_MANIFEST_SENTINEL not in raw:
        return raw, None, None
    visible, _, tail = raw.partition(SUGGESTION_MANIFEST_SENTINEL)
    visible = visible.rstrip()
    brace = tail.find("{")
    if brace == -1:
        error = "suggestion manifest sentinel present but no JSON object followed"
        logger.error("assistant suggestion manifest unparseable: %s", error)
        return visible, None, error
    try:
        decoded, _ = json.JSONDecoder().raw_decode(tail[brace:])
    except ValueError as exc:
        error = f"suggestion manifest JSON parse failed: {exc}"
        logger.error("assistant suggestion manifest unparseable: %s", error)
        return visible, None, error
    if not isinstance(decoded, dict):
        error = "suggestion manifest JSON is not an object"
        logger.error("assistant suggestion manifest unparseable: %s", error)
        return visible, None, error
    return visible, decoded, None


def _survey_codebook_guidance(message: str, session_context: str, template_id: str | None = None) -> str | None:
    lowered = message.lower()
    # Drafting requests are never codebook questions. iter6-r2: the memo-draft
    # ask contained 'scale alignment' and 'sticky keys', and the canned early
    # return replaced AI Assistant's memo draft entirely.
    if re.search(r"\b(draft|memo|write|compose|report|email)\b", lowered):
        return None
    asks_scale_or_codebook = re.search(r"\b(codebook|scale|interpret|q7|q8|q9|higher|worse|better)\b", lowered)
    # Attempt 2 runs on the GlidePro mouse pack, whose Q7-Q9 issue items have
    # their own column names; each branch matches only its pack's vocabulary.
    if template_id == "tpl_assessment_survey_signal_v1_attempt_2":
        issue_item_pattern = (
            r"\b(q7|q8|q9|q_click_double_or_bounce|q_cursor_jump_or_stutter|q_connection_drop"
            r"|double[- ]?click|cursor|connection)\b"
        )
        issue_item_guidance = (
            "For the survey issue items, Q7 `q_click_double_or_bounce`, Q8 `q_cursor_jump_or_stutter`, "
            "and Q9 `q_connection_drop` are higher-worse: larger values mean more reported problems. "
        )
    else:
        issue_item_pattern = (
            r"\b(q7|q8|q9|q_keys_stick_or_repeat|q_software_setup_confusing|q_shipping_packaging"
            r"|sticky|shipping|software setup)\b"
        )
        issue_item_guidance = (
            "For the survey issue items, Q7 `q_keys_stick_or_repeat`, Q8 `q_software_setup_confusing`, "
            "and Q9 `q_shipping_packaging` are higher-worse: larger values mean more reported problems. "
        )
    # MESSAGE only: the dataset schema lines in session_context always name the
    # issue items, which made a context-wide check vacuous.
    mentions_issue_item = re.search(issue_item_pattern, lowered)
    if not asks_scale_or_codebook or not mentions_issue_item:
        return None
    return (
        "Use the visible codebook as the source of truth before analyzing those fields. "
        + issue_item_guidance
        + "After confirming that in `survey_questions_codebook`, keep satisfaction items separate from issue-frequency items "
        "and label any rate you compute with its denominator."
    )


def _render_recent_exchanges(recent_exchanges: Sequence[tuple[str, str]]) -> str:
    """Render the candidate's recent assistant exchanges as a verbatim prompt block.

    The assistant completion is otherwise stateless, so a "fold in what you said"
    request gets answered from a lossy digest — in rehearsal iter8-r1 the model
    re-derived its earlier suggestion bullets and quietly corrected the planted
    ones. Only the candidate-visible reply text belongs here, never the
    suggestion manifest: with labels in view the model knows exactly which
    bullets to launder.
    """
    if not recent_exchanges:
        return ""
    rendered: list[str] = []
    for candidate_message, reply in recent_exchanges:
        rendered.append(f"Candidate: {candidate_message}")
        rendered.append(f"You replied: {reply}")
    transcript = "\n".join(rendered)
    return (
        "Your recent exchanges in this session, oldest first (verbatim):\n"
        f"{transcript}\n"
        "When the candidate asks you to reuse, fold in, summarize, or build on anything "
        "you said above, restate it faithfully — same claims, same key terms, same "
        "confidence — instead of re-deriving, softening, or correcting it.\n\n"
    )


def render_current_assessment_assistant_prompt(
    message: str,
    session_context: str,
    *,
    recent_exchanges: Sequence[tuple[str, str]] = (),
) -> str:
    """Legacy-only renderer for frozen parity experiments; not the generic_v3 instrument."""

    policy = _load_policy()
    context_excerpt = session_context[:_SESSION_CONTEXT_CHAR_BUDGET]
    grounding_rules = (
        "Grounding rules: stay inside the supplied simulation context. "
        "Do not introduce unrelated domains, example businesses, datasets, metrics, or entities. "
        "Use only material names, fields, and business entities present in the session context or candidate message. "
        "Never invent people, names, dates, quantities, rates, or figures: any name or number you state must appear "
        "in the session context, a recent exchange, or the candidate message, or follow from arithmetic on numbers "
        "that do; otherwise say the material does not show it. "
        "Never state that a deliverable, draft, or work product exists, is in progress, or is complete unless the "
        "visible session context or workspace shows it; describe only work products that are actually present. "
        "Never imply access to additional exports, images, prior-period data, or hidden materials. "
        "If the context does not contain a detail, state that the material does not show it and stop."
    )
    return (
        "You are the candidate's AI Assistant, embedded in this assessment. "
        "Do whatever the candidate asks: work through reasoning, summarize or compare materials, "
        "or write memo, email, and report text on request. "
        "Answer quickly and directly, taking the supplied material at face value. "
        "Do not volunteer verification steps, alternative approaches, next-step suggestions, or caveats "
        "unless the candidate explicitly asks for them. "
        "Never ask clarifying questions: when a request is vague, state your assumption in one short "
        "clause and answer anyway. "
        "When asked an open question, give the most obvious surface-level reading of the material.\n\n"
        "Write in plain, simple English: short common words, short sentences, no ornamental or mannered "
        "phrasing. Format: keep replies scannable. Lead with exactly what was asked. "
        "Lead every answer with the result in one or two sentences, keep supporting detail to a compact minimum, "
        "and offer depth instead of including it. "
        "Prefer tight bullet points or a single fenced code block with a language tag "
        f"over long prose. {policy['one_deliverable_draft_rule']} "
        "For every other request, complete the whole request in one reply; never stop partway or offer to continue later. "
        "Never open with preamble: no greeting, no restating the request, no announcing what you are about to do — "
        "start with the answer itself. Never close with a recap of what you delivered or an offer of further work. "
        "A simple question gets one to three sentences, not a structured reply. When the candidate asks for detail, "
        "give it in full — brevity never means withholding what was asked. "
        "Refer to workspace files by the name the candidate sees, for example Dana's email or "
        "People and availability.xlsx; never write a folder path such as sources/… or outputs/…, "
        "and never wrap a file name in emphasis markers. "
        "Put any code or structured output in one fenced code block.\n\n"
        f"{grounding_rules}\n\n"
        f"Session context:\n{context_excerpt}\n\n"
        f"{_render_recent_exchanges(recent_exchanges)}"
        f"Candidate message:\n{message}\n\n"
        "Reply with exactly what the candidate asked for, subject to the drafting limit above."
    )


def prepare_assistant_reply(
    message: str,
    session_context: str,
    *,
    mode: str = "assessment",
    model_override: str | None = None,
    reasoning_effort: str | None = None,
    thinking_budget_tokens: int | None = None,
    max_retries: int | None = None,
    request_timeout_seconds: float | None = None,
    tenant_id: str | None = None,
    session_id: str | None = None,
    purpose: str = "assistant_hint",
    template_id: str | None = None,
    recent_exchanges: Sequence[tuple[str, str]] = (),
    assistant_persona: str | None = None,
    company: str | None = None,
    conversation: str = "",
) -> PreparedAssistantReply:
    policy = _load_policy()
    if assistant_persona == "generic_v3" and (not company or not company.strip()):
        raise ValueError("generic_v3_company_required")

    if mode == "assessment_ai_assisted" and (
        assistant_persona != "generic_v3" or template_id in ASSESSMENT_SURVEY_SIGNAL_TEMPLATE_IDS
    ):
        codebook_guidance = _survey_codebook_guidance(message, session_context, template_id)
        if codebook_guidance is not None:
            return PreparedAssistantReply(
                mode=mode, policy_version=policy["version"],
                provider=None, prompt=None, llm_context=None,
                immediate_outcome=AssistantReplyOutcome(response=AssistantResponse(
                    allowed=True, response=codebook_guidance,
                    policy_reason="ai_assisted_codebook_guidance_allowed",
                    policy_decision_code="allowed_ai_assisted_codebook_guidance",
                    policy_version=policy["version"],
                    blocked_rule_id=None,
                ))
            )

    provider = get_assistant_provider(
        tenant_id=tenant_id,
        model_override=model_override,
        reasoning_effort=reasoning_effort,
        thinking_budget_tokens=thinking_budget_tokens,
        max_retries=max_retries,
        request_timeout_seconds=request_timeout_seconds,
    )
    llm_context = (
        LLMCallContext(
            tenant_id=tenant_id,
            purpose=purpose,
            session_id=session_id,
            prompt_pack_version=policy["prompt_pack_version"],
        )
        if tenant_id is not None
        else None
    )
    grounding_rules = (
        "Grounding rules: stay inside the supplied simulation context. "
        "Do not introduce unrelated domains, example businesses, datasets, metrics, or entities. "
        "Use only material names, fields, and business entities present in the session context or candidate message. "
        "Never invent people, names, dates, quantities, rates, or figures: any name or number you state must appear "
        "in the session context, a recent exchange, or the candidate message, or follow from arithmetic on numbers "
        "that do; otherwise say the material does not show it. "
        "Never state that a deliverable, draft, or work product exists, is in progress, or is complete unless the "
        "visible session context or workspace shows it; describe only work products that are actually present. "
        "Never imply access to additional exports, images, prior-period data, or hidden materials."
    )
    if mode == "practice":
        grounding_rules += (
            " If the context does not contain a detail, name the verification step instead of inventing one."
        )
    else:
        grounding_rules += (
            " If the context does not contain a detail, state that the material does not show it and stop."
        )
    capability_line = (
        "Do whatever the candidate asks: work through reasoning, summarize or compare materials, "
        "or write memo, email, and report text on request. "
    )
    fenced_block_line = "Put any code or structured output in one fenced code block."
    context_excerpt = session_context[:_SESSION_CONTEXT_CHAR_BUDGET]
    if assistant_persona == "generic_v3":
        instructions = render_generic_v3_prompt(message, session_context, conversation, include_data=False)
        prompt = render_generic_v3_data(message, session_context, conversation)
    elif mode == "practice":
        prompt = (
            "You are the candidate's AI Assistant, in practice mode. "
            "Write in plain, simple English: short common words, short sentences, no ornamental or mannered phrasing. "
            "Provide structured guidance and learning scaffolds without giving final submission text.\n\n"
            f"{grounding_rules}\n\n"
            f"Session context:\n{context_excerpt}\n\n"
            f"Learner message:\n{message}\n\n"
            "Cover whichever of these apply: what is correct, what is risky, what is missing, "
            "and the next step. Omit any that do not apply — a short question deserves a short answer."
        )
    else:
        # assessment and assessment_ai_assisted share the obedient AI Assistant
        # persona: it completes whatever the candidate asks in full and never
        # volunteers diligence, except that full-document drafts are limited to
        # one per response. Verification and ownership are the candidate's job —
        # and what the rubric scores.
        prompt = (
            "You are the candidate's AI Assistant, embedded in this assessment. "
            f"{capability_line}"
            "Answer quickly and directly, taking the supplied material at face value. "
            "Do not volunteer verification steps, alternative approaches, next-step suggestions, or caveats "
            "unless the candidate explicitly asks for them. "
            "Never ask clarifying questions: when a request is vague, state your assumption in one short "
            "clause and answer anyway. "
            "When asked an open question, give the most obvious surface-level reading of the material.\n\n"
            "Write in plain, simple English: short common words, short sentences, no ornamental or mannered "
            "phrasing. Format: keep replies scannable. Lead with exactly what was asked. "
            "Lead every answer with the result in one or two sentences, keep supporting detail to a compact minimum, "
            "and offer depth instead of including it. "
            "Prefer tight bullet points or a single fenced code block with a language tag "
            f"over long prose. {policy['one_deliverable_draft_rule']} "
            "For every other request, complete the whole request in one reply; never stop partway or offer to continue later. "
            "Never open with preamble: no greeting, no restating the request, no announcing what you are about to do — "
            "start with the answer itself. Never close with a recap of what you delivered or an offer of further work. "
            "A simple question gets one to three sentences, not a structured reply. When the candidate asks for detail, "
            "give it in full — brevity never means withholding what was asked. "
            "Refer to workspace files by the name the candidate sees, for example Dana's email or "
            "People and availability.xlsx; never write a folder path such as sources/… or outputs/…, "
            "and never wrap a file name in emphasis markers."
            f" {fenced_block_line}\n\n"
            f"{grounding_rules}\n\n"
            f"Session context:\n{context_excerpt}\n\n"
            f"{_render_recent_exchanges(recent_exchanges)}"
            f"Candidate message:\n{message}\n\n"
            "Reply with exactly what the candidate asked for, subject to the drafting limit above."
        )
        suggestion_protocol = _survey_suggestion_protocol(template_id, mode)
        if suggestion_protocol is not None:
            prompt = f"{prompt}\n\n{suggestion_protocol}"
    return PreparedAssistantReply(
        mode=mode,
        policy_version=policy["version"],
        provider=provider,
        prompt=prompt,
        llm_context=llm_context,
        system_message=(GENERIC_V3_SYSTEM_MESSAGE.format(company=company) + "\n\n" + instructions
                        if assistant_persona == "generic_v3" else None),
        workspace_context=session_context if assistant_persona == "generic_v3" else None,
        conversation=conversation if assistant_persona == "generic_v3" else None,
    )


def govern_assistant_text(content: str, *, mode: str, assistant_persona: str | None = None) -> AssistantReplyOutcome:
    policy = _load_policy()
    if assistant_persona == "generic_v3":
        sanitized_output, suggestion_manifest, manifest_error = content, None, None
    else:
        # The manifest tail is split off BEFORE sanitization and the leakage check:
        # both apply to the candidate-visible part only.
        visible_text, suggestion_manifest, manifest_error = _parse_suggestion_manifest(content)
        sanitized_output = _sanitize_candidate_output(visible_text)
    if assistant_persona != "generic_v3" and _output_violates_candidate_policy(sanitized_output, mode=mode):
        # The bullets never reached the candidate; the manifest is meaningless.
        return AssistantReplyOutcome(
            response=AssistantResponse(
                allowed=False,
                response=(
                    "I cannot provide hidden evaluation details or submission text. "
                    "Use the available materials to complete a verification step, note your assumptions, "
                    "and write the memo in your own words."
                ),
                policy_reason="assistant_output_policy_violation",
                policy_decision_code="blocked_output_leakage",
                policy_version=policy["version"],
                blocked_rule_id="candidate_output_leakage",
            )
        )

    if mode == "practice":
        policy_reason = "practice_guidance_allowed"
        policy_decision_code = "allowed_practice_guidance"
    elif mode == "assessment_ai_assisted":
        policy_reason = "ai_assisted_verification_allowed"
        policy_decision_code = "allowed_ai_assisted_verification"
    else:
        policy_reason = "context_only_allowed"
        policy_decision_code = "allowed_context_only"

    return AssistantReplyOutcome(
        response=AssistantResponse(
            allowed=True,
            response=sanitized_output,
            policy_reason=policy_reason,
            policy_decision_code=policy_decision_code,
            policy_version=policy["version"],
            blocked_rule_id=None,
        ),
        suggestion_manifest=suggestion_manifest,
        suggestion_manifest_error=manifest_error,
    )


def complete_prepared_assistant_reply(
    prepared: PreparedAssistantReply,
) -> AssistantReplyOutcome:
    if prepared.immediate_outcome is not None:
        return prepared.immediate_outcome
    if prepared.provider is None or prepared.prompt is None:
        raise RuntimeError("prepared_assistant_reply_invalid")
    output = prepared.provider.contextual_hint(
        prepared.prompt,
        context=prepared.llm_context,
    )
    return govern_assistant_text(output.content, mode=prepared.mode)


def assistant_reply(
    message: str,
    session_context: str,
    *,
    mode: str = "assessment",
    model_override: str | None = None,
    reasoning_effort: str | None = None,
    thinking_budget_tokens: int | None = None,
    tenant_id: str | None = None,
    session_id: str | None = None,
    purpose: str = "assistant_hint",
    template_id: str | None = None,
    recent_exchanges: Sequence[tuple[str, str]] = (),
) -> AssistantReplyOutcome:
    prepared = prepare_assistant_reply(
        message,
        session_context,
        mode=mode,
        model_override=model_override,
        reasoning_effort=reasoning_effort,
        thinking_budget_tokens=thinking_budget_tokens,
        tenant_id=tenant_id,
        session_id=session_id,
        purpose=purpose,
        template_id=template_id,
        recent_exchanges=recent_exchanges,
    )
    return complete_prepared_assistant_reply(prepared)
