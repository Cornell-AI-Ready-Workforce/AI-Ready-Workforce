"""WS22 feedback assistant boundary. No score computation or persistence lives here."""
from __future__ import annotations

import json
import re
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from typing import Literal
from dataclasses import replace
from functools import lru_cache
import logging
from time import perf_counter

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.config import get_settings
from app.providers.hedged_call import HedgeOutcome, hedged_call
from app.schemas.task_families import ModelInvocationTrace
from app.content.file_extensions import KNOWN_FILE_EXTENSIONS
from app.services.feedback_prose import WRITING_STANDARD, balanced_quote_spans, verified_quote_spans
from app.services.feedback_labels import feedback_labels_for_bundle, render_feedback_labels


def replace_source_titles(text, sources, *, counts=None):
    """Use plain source titles outside quote spans; tally matched names when requested."""
    titles = {}
    for source in sources:
        title, plain_title = source["title"], source["plain_title"]
        stem, dot, suffix = title.rpartition(".")
        known_extension = dot and suffix.strip().lower() in KNOWN_FILE_EXTENSIONS
        if title == plain_title or (not known_extension and "_" not in title and "-" not in title):
            continue
        titles[title] = plain_title
        if known_extension and ("_" in stem or "-" in stem):
            titles[stem] = plain_title
    if not titles:
        return text
    names = sorted(titles, key=len, reverse=True)
    pattern = re.compile(r"(?<![\w.-])(?:" + "|".join(f"({re.escape(name)})" for name in names)
                         + r")(?![\w-]|\.\w)", re.I)
    parts, cursor = [], 0
    for span in [*balanced_quote_spans(text), dict(start=len(text), end=len(text))]:
        part, count = pattern.subn(lambda match: titles[names[match.lastindex - 1]], text[cursor:span["start"]])
        if counts is not None:
            counts[0] += count
        parts.extend((part, text[span["start"]:span["end"]]))
        cursor = span["end"]
    return "".join(parts)


# L180: Only the chat reader replaces spreadsheet source bodies with their titles.
CHAT_SPREADSHEET_SUFFIXES = {"xlsx", "xls", "csv", "tsv"}


def feedback_reader_input(bundle, *, reader):
    """Project the same frozen facts; chat receives reasons without hidden levels."""
    bundle = {**bundle, "feedback_labels": feedback_labels_for_bundle(bundle),
              "moves": [{key: value for key, value in move.items() if key != "closest_message"}
                        for move in bundle["moves"]]}
    keys = ("version", "rule_version", "task_version", "task_prompt", "feedback_labels", "messages", "sources", "final_files",
            "revisions", "events", "moves", "prompt_labels", "plan_items", "judges")
    if reader == "tips":
        return {key: deepcopy(bundle[key]) for key in ("version", "rule_version", "task_version", "task_prompt", "feedback_labels",
            "messages", "sources", "final_files", "moves", "plan_items")}
    data = {key: deepcopy(bundle[key]) for key in keys}
    if reader == "chat":
        for source in data["sources"]:
            _, dot, suffix = source["title"].rpartition(".")
            if dot and suffix.lower() in CHAT_SPREADSHEET_SUFFIXES:
                source["text"] = source["title"]
        data["judges"] = {dimension: {"runs": [{key: run[key] for key in ("reason", "quotes")} for run in judge["runs"]]}
                          for dimension, judge in bundle["judges"].items()}
        data["scores"] = {key: {"shown": value["shown"]} for key, value in bundle["scores"].items() if key != "deliver"}
        data["served_feedback"] = deepcopy(bundle["served_feedback"])
    else:
        raise ValueError("feedback_reader_invalid")
    return data


logger = logging.getLogger(__name__)


def _dict(value):
    return value.model_dump(mode="json") if isinstance(value, BaseModel) else value


class EvidenceRef(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(description='The id of the text the span comes from: a message_id, a revision_id, a source_id, the slot_id of a final document, a plan item_id, or judge:<dimension> for a judge reason.')
    exact_span: str = Field(min_length=1, description='A substring copied without change from that text.')
    claim_field: str = Field(description='The name of the field that states the fact this span supports.')


class FactRef(EvidenceRef):
    source_id: str = Field(description='The id of the text the span comes from: a message_id, a revision_id, a source_id, or the slot_id of a final document.')


class TipEvidenceRef(EvidenceRef):
    source_id: str = Field(description='The id of the text the span comes from: a message_id, a revision_id, a source_id, the slot_id of a final document, or a plan item_id.')


class Tip(BaseModel):
    model_config = ConfigDict(extra="forbid")
    move_id: str = Field(description='The move_id from selected_tips.')
    kind: Literal["message", "action"] = Field(description='The kind from selected_tips: message or action.')
    message: str | None = Field(description="For kind message: one or two sentences, each of at most 20 words, that you could send to the AI next time, at a point where the move's rule would be met. Null for kind action.")
    action: str | None = Field(description="For kind action: one short sentence on what to do in the workspace, for example open the final {deliverables_and} after the AI's last change and read them before you submit. Null for kind message.")
    priority_reason: str = Field(min_length=1, description="One sentence on why this move matters here, from the plan item or judge's quote in priority_ref, or from the move rule when priority_ref is null.")
    plan_item_id: str | None = Field(description='The item_id in priority_ref when it is a plan item. Null otherwise.')
    fact_refs: list[FactRef] = Field(description='One entry for every number, name, date or rule the message or action states, with claim_field "message" or "action". Empty when it states none.')


class TipBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tips: list[Tip] = Field(max_length=3, description='One entry per failed tip, in the same order.')


class TipVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")
    move_id: str = Field(description='The move_id of the tip checked.')
    rule_met: Literal["pass", "fail", "not_applicable"] = Field(description='Would the message earn the move under its rule? not_applicable for a kind action tip.')
    meaning_supported: Literal["pass", "fail", "not_applicable"] = Field(description="Does every fact in the tip keep the source's subject, value, unit and time? not_applicable when the tip states no fact.")
    options_allowed: Literal["pass", "fail", "not_applicable"] = Field(description='Is every alternative the tip proposes one the task offers for that decision? not_applicable when it proposes none.')
    gap_exists: Literal["pass", "fail", "not_applicable"] = Field(description='Is the gap the tip names shown by a plan item with verdict wrong? not_applicable when the tip names no gap.')
    failed_conditions: list[str] = Field(description='One short phrase per failed question, naming what was missing or wrong. Empty when nothing failed.')
    evidence_refs: list[TipEvidenceRef] = Field(description='The exact spans used to decide, with claim_field the name of the question. Empty when every answer is not_applicable.')


class TipChecks(BaseModel):
    model_config = ConfigDict(extra="forbid")
    checks: list[TipVerdict] = Field(description='One entry per tip, in the same order.')


CARD_REWRITE_REQUEST = 'Your previous answer failed the checks in failed_checks. Write this answer again and fix every listed check. Each entry names the field that failed and what it needs. Copy every line that no entry names from previous_answer without change. Answer with one JSON object that matches the schema.'
EVIDENCE_DEFINITIONS = """Request: a message from the person to the AI. It shows what the person asked for, not what happened next.
Clicked option: a message the person sent by clicking one of the options the AI offered in a question. It carries answers (the question's message id) and answer_kind clicked_option. When you cite a clicked option, say that the person chose it from the AI's options.
Answer: a message from the AI.
Change: a difference between two revisions of a document, or the final document. Only a revision or the final document shows that something changed.
Open event: a file was opened. It does not show that the file was checked.
Fact: a subject, a value and, where it matters, a unit and a time, as the source states them. A duration in the {primary_label} is not the maximum the source allows.
Gap: a required fact that the final document leaves out or gets wrong, shown by a plan item with verdict wrong and the condition that failed.
Move rule: the sentence in moves[].rule that says what earns the move.
Exact span: a substring copied without change from one message, revision, source or document in the evidence."""
TIP_CHECK_RULES = """You check proposed feedback tips against the evidence. For each tip, answer four closed questions. You do not rewrite the tip.
rule_met: pass when the message, sent at a point in this conversation where the move's rule could be met, would earn the move under moves[].rule; fail when it would not; not_applicable for a kind action tip. For a Description move, pass only when the message adds something that task_prompt and the {primary_source_label} do not say.
meaning_supported: pass when every fact in the tip keeps the source's subject, value, unit and time; fail when a fact is changed, invented, or used as the wrong kind of value; not_applicable when the tip states no fact.
options_allowed: pass when every alternative the tip proposes is one the task brief, the {primary_source_label} or the sources offer for that decision; fail when it proposes one they do not offer; not_applicable when the tip proposes no alternative.
gap_exists: pass when the gap the tip names is a required fact that the final document leaves out or gets wrong, shown by a plan item with verdict wrong; fail when the final document contains the fact or no plan item is wrong on it; not_applicable when the tip names no gap.
For each question that fails, write one short phrase that says what was missing or wrong, so that a writer can fix the tip from your phrase alone.
Copy every span in evidence_refs without change from one message, source, final document or plan item in the evidence.
Use only the evidence. Answer with one JSON object that matches the schema."""
TIP_CHECK_EXAMPLES = """Science fair scenario, not this task.
Tip, kind message: "The plan lists 14 tables. Check that against the booking sheet." The booking sheet shows 12 tables and the final plan says 14; the move needs a named value and a source. rule_met pass; meaning_supported pass; options_allowed not_applicable; gap_exists not_applicable; failed_conditions empty.
Tip, kind message: "Check the numbers." No value and no source named, so the message would not earn the move. rule_met fail; failed_conditions: "names no value and no source to check against".
Tip, kind message: "The plan leaves out the safety briefing." The final plan holds the briefing and no plan item on it is wrong. gap_exists fail; failed_conditions: "the final plan holds the safety briefing; no plan item is wrong on it".
Tip, kind message: "Hold the fair in the library instead." The brief offers the gym and the cafeteria only. options_allowed fail; failed_conditions: "the library is not an option the brief offers; the brief offers the gym and the cafeteria"."""
TIP_CHECK_OUTPUT_DESCRIPTION = """checks: one entry per tip, in the same order, with the tip's move_id.
rule_met, meaning_supported, options_allowed, gap_exists: pass, fail or not_applicable as defined.
failed_conditions: one short phrase for each question that failed, naming what was missing or wrong. Empty when nothing failed.
evidence_refs: the exact spans you used to decide, each with the id of the message, source, final document or plan item it comes from. Empty when every answer is not_applicable."""
TIP_CHECK_REQUEST = 'Check every tip. Answer with one JSON object that matches the schema.'
TIP_REPAIR_RULES = """You rewrite feedback tips that failed a check. Keep each tip's move_id and kind. Do not add a tip and do not drop one.
Each entry in failed_tips holds the tip, its failure codes in failures, the checker's notes on what was missing or wrong in checker_notes, and the checker's spans from the evidence in checker_refs. Read the notes first: they say what to change. Fix every failure.
Failure codes:
rule_met: the message would not earn its move under moves[].rule. Write a message that meets the rule at a point in this conversation.
meaning_supported: a fact does not match its source. State the fact as the source states it, with its subject, value, unit and time.
options_allowed: the tip proposes an option the task does not offer. Propose only an option the brief, the {primary_source_label} or the sources offer.
checker_notes: the checker found a fault and wrote it in checker_notes. Fix what the note says.
fact_ref: a fact reference is not an exact span of a source, a message, a revision or a final document. Copy the span without change.
quote: a double-quoted span in the tip is not an exact span of a message, a revision, a source or a final document, or it holds an email address or a URL. Copy a span without change from the evidence, or remove the quotation marks and say it in your own words.
unsupported_token: a number or a name in the tip is not in the evidence. Use only numbers and names from the evidence.
gap_item: the tip names a gap or a plan item, but no plan item with verdict wrong supports it. Point plan_item_id at a plan item with verdict wrong and name the gap it shows, or write the tip with no gap claim and no plan_item_id.
Use only the evidence. Answer with one JSON object that matches the schema."""
TIP_REPAIR_EXAMPLES = """Science fair scenario, not this task.
tip, kind message, right: message "The schedule says 1:30 and the note says 2 pm. Check which is right and fix the other one."
tip, kind action, right: action "Open the schedule and the note after the AI's last change and read both before you submit."
Failed tip, kind message: "Check the numbers." failures: rule_met. checker_notes: "names no value and no source to check against". Rewritten: "The plan lists 14 tables. Check that against the booking sheet."
Failed tip, kind message: "The price list says $4.50 per fruit cup; check the total." failures: meaning_supported. checker_notes: "the price list says $4.20 per fruit cup, not $4.50". Rewritten: "The price list says $4.20 per fruit cup. Check the total against it."
"""
TIP_REPAIR_OUTPUT_DESCRIPTION = 'tips: one entry per failed tip, in the same order, with the same fields as a tip: move_id, kind, message, action, priority_reason, plan_item_id, fact_refs. fact_refs: one entry for every number, name, date or rule the new text states, each an exact span copied from the evidence.'
TIP_REPAIR_REQUEST = 'Rewrite every failed tip. Answer with one JSON object that matches the schema.'


TIP_CHECK_PROMPT = "\n".join(("## Rules", TIP_CHECK_RULES, "## Definitions", EVIDENCE_DEFINITIONS,
                              "## Examples", TIP_CHECK_EXAMPLES, "## Output", TIP_CHECK_OUTPUT_DESCRIPTION))
TIP_REPAIR_PROMPT = "\n".join(("## Rules", TIP_REPAIR_RULES, WRITING_STANDARD, "## Definitions", EVIDENCE_DEFINITIONS,
                               "## Examples", TIP_REPAIR_EXAMPLES, "## Output", TIP_REPAIR_OUTPUT_DESCRIPTION))


def render_prompt(rules, data, task):
    return rules + "\n## Evidence\n" + json.dumps(data, ensure_ascii=False, default=str) + "\n## Task\n" + task


def _plan_item_texts(item):
    conditions = item.get("conditions") or ()
    return [condition["note"] for condition in conditions] + [
        citation["quote"] for condition in conditions for citation in condition["citations"]]


def evidence_texts(bundle):
    result = {source["source_id"]: (source["text"], "source") for source in bundle["sources"]}
    result.update({message["message_id"]: (message.get("body") or "", message["role"]) for message in bundle["messages"]})
    result.update({item["revision_id"]: (item["text"], "final") for item in bundle["final_files"]})
    for item in bundle.get("revisions", []):
        text = result[item["content_ref"]][0] if item.get("content_ref") else item["content"]
        result[item["revision_id"]] = (item.get("added_lines", text) if item["created_by_actor"] == "candidate" else text,
                                       item["created_by_actor"])
    result.update({item["slot_id"]: (item["text"], "final") for item in bundle["final_files"]})
    result.update({item["item_id"]: (item["evidence"], "verdict") for item in bundle["plan_items"]})
    result.update({"judge:" + dimension: ("\n".join(run["reason"] for run in judge["runs"]), "judge")
                   for dimension, judge in bundle.get("judges", {}).items()})
    for card in (bundle.get("served_feedback") or {}).get("cards", {}).values():
        for line in card.get("did_well", []) + card.get("improve", []):
            text = "\n".join(line[key] for key in ("line", "observation", "why") if line.get(key))
            if line.get("line_id") and text:
                result["card:" + line["line_id"]] = (text, "served_card")
            if line.get("try_message") and line.get("line_id"):
                result["tip:" + line["line_id"]] = (line["try_message"], "served_tip")
    return result


def fact_texts(bundle):
    return quote_texts(bundle)


def quote_texts(bundle):
    result = {key: text for key, (text, kind) in evidence_texts(bundle).items()
              if kind in {"source", "candidate", "assistant", "final"}}
    result.update({item["revision_id"]: item["text"] for item in bundle["final_files"]})
    for item in bundle.get("revisions", []):
        result[item["revision_id"]] = result[item["content_ref"]] if item.get("content_ref") else item["content"]
    return result


def _source_titles(source_id, bundle):
    return [source.get(key, "") for source in bundle["sources"] if source["source_id"] == source_id
            for key in ("title", "plain_title")]


def valid_ref(ref, bundle, *, candidate=False, fact=False, plan_item_text=False):
    ref = _dict(ref)
    if not candidate and ref["exact_span"] and any(ref["exact_span"] in title
                                                for title in _source_titles(ref["source_id"], bundle)):
        return True
    if fact:
        return bool(ref["exact_span"] and ref["exact_span"] in fact_texts(bundle).get(ref["source_id"], ""))
    entry = evidence_texts(bundle).get(ref["source_id"])
    if plan_item_text and entry and entry[1] == "verdict":
        item = next(item for item in bundle["plan_items"] if item["item_id"] == ref["source_id"])
        return bool(not candidate and ref["exact_span"]
                    and any(ref["exact_span"] in text for text in _plan_item_texts(item)))
    return bool(entry and ref["exact_span"] and ref["exact_span"] in entry[0]
                and (not candidate or entry[1] == "candidate"))


def valid_card_fact_ref(ref, bundle):
    return valid_ref(ref, bundle, fact=True)


def _quotes_are_verified(texts, evidence):
    return all(balanced_quote_spans(text) == verified_quote_spans(text, evidence) for text in texts if text)


def unsupported_fact_tokens(text, bundle):
    pool = " ".join(text for text, kind in evidence_texts(bundle).values() if kind not in {"served_card", "served_tip"}) + " " + bundle["task_prompt"]
    pool += " " + " ".join(move["rule"] for move in bundle["moves"])
    pool += " " + " ".join(source.get(key, "") for source in bundle["sources"] for key in ("plain_title", "title"))
    # A capitalised word that starts a sentence or a bullet is grammar, not a fact.
    tokens = [match.group().rstrip(',.:/-') if match.group()[0].isdigit() else match.group().removesuffix("'s").removesuffix("’s")
              for match in re.finditer(r"\b\d[\d,.:%/-]*|\b[A-Z][\w’'-]*", text)
              if match.group()[0].isdigit() or not re.search(r"(?:^|[.!?:]\s+|\n\s*(?:[-*]\s+)?)$", text[:match.start()])]
    return any(not re.search(r"(?<!\w)" + re.escape(token) + r"(?!\w)", pool) for token in tokens)


def local_tip_failures(tip, bundle):
    from app.services.steps_chat import tip_kind

    failures = []
    text = tip.action if tip.kind == "action" else tip.message
    if (not text or tip.kind != tip_kind(tip.move_id)
            or (tip.message is not None) == (tip.action is not None)):
        return ["type"]
    if not _quotes_are_verified((text,), quote_texts(bundle).values()):
        failures.append("quote")
    if any(not valid_card_fact_ref(ref, bundle) for ref in tip.fact_refs):
        failures.append("fact_ref")
    if tip.kind == "message" and unsupported_fact_tokens(text, bundle):
        failures.append("unsupported_token")
    if tip.plan_item_id and not any(item["item_id"] == tip.plan_item_id and item["verdict"] == "wrong" for item in bundle["plan_items"]):
        failures.append("gap_item")
    if tip.kind == "action" and not bundle["final_files"]:
        failures.append("action_unavailable")
    return list(dict.fromkeys(failures))


def inline_schema(schema: dict, *, primary_label: str = 'plan') -> dict:
    """Inline the finite Pydantic response schemas for strict provider output."""
    definitions = schema.get("$defs", {})

    def expand(value):
        if isinstance(value, list):
            return [expand(item) for item in value]
        if not isinstance(value, dict):
            return value
        if "$ref" in value:
            return expand({**definitions[value["$ref"].rsplit("/", 1)[-1]],
                           **{key: child for key, child in value.items() if key != "$ref"}})
        return {key: (child.replace('{primary_label}', primary_label)
                      if key == 'description' and isinstance(child, str)
                      else {name: expand(prop) for name, prop in child.items()} if key == "properties" else expand(child))
                for key, child in value.items() if key not in {"$defs", "title", "format", "default"}}

    return expand(schema)


def feedback_response_schema(model, bundle):
    labels = feedback_labels_for_bundle(bundle)
    schema = inline_schema(model.model_json_schema(), primary_label=labels["primary_label"])
    move_ids = [move["move_id"] for move in bundle.get("moves", [])]
    item_ids = [item["item_id"] for item in bundle.get("plan_items", [])]

    def constrain(node):
        if isinstance(node, list):
            for child in node:
                constrain(child)
        elif isinstance(node, dict):
            if "description" in node:
                node["description"] = render_feedback_labels(node["description"], labels)
            for name, prop in node.get("properties", {}).items():
                if name in {"move_id", "flagged_move_id", "flagged_plan_item_id", "plan_item_id", "item_id"}:
                    values = move_ids if name in {"move_id", "flagged_move_id"} else item_ids
                    prop["enum"] = values + ([None] if any(option.get("type") == "null" for option in prop.get("anyOf", [])) else [])
                elif name == "move_ids":
                    prop["items"]["enum"] = move_ids
            for child in node.values():
                constrain(child)
    constrain(schema)
    return schema


CARD_HEDGE_AFTER_SECONDS = 90


@lru_cache(maxsize=1)
def _card_hedge_executor():
    # Each worker job can run five card writers, so every concurrent writer needs a hedge slot.
    return ThreadPoolExecutor(max_workers=get_settings().worker_concurrency * 5, thread_name_prefix="feedback-card-hedge")


def _structured_attempt(provider, context, purpose, rules, data, schema, task, traces, *, effort, collect_raw):
    started = perf_counter()
    output = None
    failure = None
    value = None
    try:
        output = provider.evaluate_structured(
            render_prompt("", data, task), response_schema=feedback_response_schema(schema, data.get("bundle", data)),
            context=replace(context, purpose=purpose), reasoning_effort=effort,
            system_message=render_feedback_labels(rules, data.get("bundle", data)["feedback_labels"]),
        )
        if collect_raw:
            value = (None, json.loads(output.content))
        parsed = schema.model_validate_json(output.content)
        return HedgeOutcome(value=(parsed, value[1] if collect_raw else None))
    except Exception as error:
        failure = "feedback_call_failed"
        return HedgeOutcome(value=value, error=error)
    finally:
        traces.append(ModelInvocationTrace(
            provider=output.provider if output else type(provider).__name__,
            model=output.model if output else getattr(provider, "model", "unknown"),
            model_served=output.model_served if output else None, purpose=purpose,
            gateway_call_id=output.gateway_call_id if output else None,
            gateway_duration_ms=output.gateway_duration_ms if output else None,
            gateway_attempted_retries=output.gateway_attempted_retries if output else None,
            gateway_attempted_fallbacks=output.gateway_attempted_fallbacks if output else None,
            latency_ms=output.latency_ms if output else round((perf_counter() - started) * 1000), failure_code=failure,
        ))


def call_structured(provider, context, purpose, rules, data, schema, task, traces, *, effort="medium", raw_answers=None):
    attempt_traces = []
    try:
        outcome = hedged_call(lambda: _structured_attempt(provider, context, purpose, rules, data, schema, task,
            attempt_traces, effort=effort, collect_raw=raw_answers is not None),
            after_seconds=CARD_HEDGE_AFTER_SECONDS, executor=_card_hedge_executor(), primary_name="feedback-card-primary")
        if raw_answers is not None and outcome.value is not None:
            raw_answers.append(outcome.value[1])
        if outcome.error is not None:
            raise outcome.error
        return outcome.value[0]
    finally:
        traces.extend(attempt_traces)


def check_tips(tips, bundle, provider, context, traces, *, diagnoses=None, effort="low"):
    from app.services.steps_chat import tip_kind

    for tip in tips:
        tip.kind = tip_kind(tip.move_id)
        if (tip.message is None) != (tip.action is None):
            text = tip.message if tip.message is not None else tip.action
            tip.message, tip.action = (None, text) if tip.kind == "action" else (text, None)
    failures = {tip.move_id: local_tip_failures(tip, bundle) for tip in tips}
    checked = [tip for tip in tips if not failures[tip.move_id]]
    if not checked:
        return failures
    data = feedback_reader_input(bundle, reader="tips")
    _card_hedge_executor()
    try:
        response = call_structured(provider, context, "feedback_assistant_tip_check", TIP_CHECK_PROMPT,
            {"bundle": data, "tips": [tip.model_dump() for tip in checked]}, TipChecks, TIP_CHECK_REQUEST, traces, effort=effort)
        if len(response.checks) != len(checked) or {check.move_id for check in response.checks} != {tip.move_id for tip in checked}:
            raise ValueError("tip_check_ids")
        for check in response.checks:
            tip = next(tip for tip in checked if tip.move_id == check.move_id)
            reasons = failures[check.move_id]
            if check.rule_met != ("not_applicable" if tip.kind == "action" else "pass"):
                reasons.append("rule_met")
            for key in ("meaning_supported", "options_allowed", "gap_exists"):
                if getattr(check, key) == "fail":
                    reasons.append(key)
            if check.failed_conditions and not reasons:
                reasons.append("checker_notes")
            refs = [ref.model_dump() for ref in check.evidence_refs if valid_ref(ref, data, plan_item_text=True)]
            if len(refs) != len(check.evidence_refs):
                reasons.append("check_reference")
            if diagnoses is not None:
                diagnoses[check.move_id] = {"checker_notes": check.failed_conditions, "checker_refs": refs}
    except (ValidationError, ValueError, TypeError, KeyError):
        for tip in checked:
            failures[tip.move_id] = ["check_unavailable"]
    return failures


def _check_tips_with_recheck(tips, bundle, provider, context, traces, *, diagnoses=None):
    """L138/L235: recheck a malformed answer or the checker's own misquote once at medium effort."""
    initial = check_tips(tips, bundle, provider, context, traces, diagnoses=diagnoses)
    final = dict(initial)
    recheck = [tip for tip in tips if initial[tip.move_id] in (["check_reference"], ["check_unavailable"])]
    if recheck:
        final.update(check_tips(recheck, bundle, provider, context, traces, diagnoses=diagnoses, effort="medium"))
    return initial, final


def validate_and_repair_tips(tips, bundle, provider, context, traces):
    diagnoses = {}
    original_kinds = {tip.move_id: tip.kind for tip in tips}
    failures, final = _check_tips_with_recheck(tips, bundle, provider, context, traces, diagnoses=diagnoses)
    ledger = [{"move_id": tip.move_id, "kind": tip.kind, "original_kind": original_kinds[tip.move_id], "initial_failures": failures[tip.move_id],
               "final_failures": final[tip.move_id], "repaired_tip": None,
               "checker_notes": diagnoses.get(tip.move_id, {}).get("checker_notes", []),
               "status": "passed" if not final[tip.move_id] else "failed"} for tip in tips]
    entries = {entry["move_id"]: entry for entry in ledger}
    survivors = {tip.move_id: tip for tip in tips if not final[tip.move_id]}
    drop_codes = {"type", "action_unavailable", "gap_exists", "check_unavailable"}
    failed = [tip for tip in tips if final[tip.move_id] and not drop_codes.intersection(final[tip.move_id])
              and failures[tip.move_id] != ["check_reference"] and final[tip.move_id] != ["check_reference"]]
    if failed:
        _card_hedge_executor()
        try:
            repair = call_structured(provider, context, "feedback_assistant_tip_repair", TIP_REPAIR_PROMPT,
                {"bundle": feedback_reader_input(bundle, reader="tips"),
                 "failed_tips": [{"tip": tip.model_dump(), "failures": final[tip.move_id],
                     "checker_notes": diagnoses.get(tip.move_id, {}).get("checker_notes", []),
                     "checker_refs": diagnoses.get(tip.move_id, {}).get("checker_refs", [])} for tip in failed]},
                TipBatch, TIP_REPAIR_REQUEST, traces, effort="low")
            if [tip.move_id for tip in repair.tips] != [tip.move_id for tip in failed]:
                raise ValueError("tip_repair_ids")
            repaired_original_kinds = {tip.move_id: tip.kind for tip in repair.tips}
            _, rechecked = _check_tips_with_recheck(repair.tips, bundle, provider, context, traces)
            for tip in repair.tips:
                entry = entries[tip.move_id]
                entry.update(repaired_tip=tip.model_dump(), repaired_original_kind=repaired_original_kinds[tip.move_id],
                             final_failures=rechecked[tip.move_id])
                if not rechecked[tip.move_id]:
                    survivors[tip.move_id] = tip
                    entry["status"] = "repaired"
        except (ValidationError, ValueError, TypeError, KeyError):
            for tip in failed:
                entries[tip.move_id]["final_failures"] = ["repair_unavailable"]
    for entry in ledger:
        if entry["move_id"] not in survivors:
            entry["status"] = "dropped"
            logger.warning("feedback_tip_dropped move_id=%s", entry["move_id"])
    return [survivors[tip.move_id] for tip in tips if tip.move_id in survivors], ledger


# L318/L321: version fixed participant feedback text, independently of release tags.
# When fixed copy changes, add a new version/hash pair in test_feedback_copy_version.py
# and apps/app/__tests__/lib/feedback-copy-version.test.ts.
# Never change an existing version's hash. Prompts and code-only edits do not bump this.
FEEDBACK_COPY_VERSION = "v0.1.18"
