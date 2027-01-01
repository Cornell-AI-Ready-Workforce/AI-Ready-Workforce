"""The feedback chat of a steps_v1 (AI Fluency Scorer) Task 1 session (L504).

The prompt uses the session's deliverable labels and count word (L547). Its data comes from Steps records.
- moves are the steps of the writer B cards the person saw, read from the served instance whose run the chat reads
  (L161). A did-well step is made, with its card quote; a card's next step is not made. rule is the step's plain
  question (L504). A final-read step (dil_6, dil_7) carries final_review from the scorer's final_file_access acts.
- the brief, labels and sources are the card writer evidence (steps_scoring.cards_evidence); final_files add the text
  of each submitted revision.
- messages, revisions and events come from the export rows of the scorer packet (steps_records.steps_packet_inputs).
The chat and tip models use the served Steps evidence. They neither read nor supply plan item IDs.
Every refusal raises ValueError with a code; feedback_chat returns it as a 409.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from aiw_scoring.engine_api import (
    affected_files, check_facts, facts_overlay, feedback_edit_evidence, feedback_sources, feedback_step_constraints,
    feedback_protection, final_reads, prepare_session,
)

from app.services.feedback_assistant import feedback_reader_input
from app.services.feedback_prompts import STEPS_CHAT_VERSION
from app.services.scoring import ScoringEvidenceOverflow
from app.services.session_evidence import _time, bounded_evidence, document_text, feedback_field_limits
from app.services.steps_binding import resolve_session_binding, unit_wording
from app.services.steps_records import StepsRecordsError, steps_packet_inputs
from app.services.steps_scoring import cards_evidence
from app.services.steps_wording import steps_wording

EVENT_TYPES = {"workspace_artifact_opened", "artifact_revision_saved"}
EVENT_KEYS = {"artifact_id", "revision_id", "actor_type", "trigger"}
# Opens the final version of at least one, or of every, AI-changed file: the steps that the scorer decides from the
# final_file_access code rule (diligence.coverage.txt items 6 and 7).
FINAL_READ_STEPS = ("dil_6", "dil_7")
# A person edit or restore of the final file is a save.
FINAL_ACTS = {"opened": "opened", "viewed": "viewed", "person_edit": "saved", "person_restore": "saved"}

def tip_kind(move_id: str) -> str:
    """Only final reads are actions in the workspace."""
    return "action" if move_id in FINAL_READ_STEPS else "message"


def steps_reader_input(bundle: dict[str, Any], served_text: str, cards: dict) -> dict[str, Any]:
    """Project the served lines without altering the saved feedback. Final reads already carry final_review."""
    served = {"text": served_text, "cards": cards}
    data = feedback_reader_input({**bundle, "served_feedback": served}, reader="chat")
    for card in data["served_feedback"]["cards"].values():
        for line in card.get("did_well", []) + card.get("improve", []):
            line.pop("plan_item_id", None)
    return data


def steps_chat_record(score: Any, *, tenant_id: str, session_id: Any, served: tuple[dict, dict], db=None) -> dict[str, Any]:
    """The chat record of a steps_v1 score: feedback_bundle, the message windows and the cards the person saw."""
    try:
        records, _ = steps_packet_inputs(tenant_id=tenant_id, session_id=str(session_id), db=db)
    except StepsRecordsError as error:
        raise ValueError(str(error)) from None
    instrument = next(row["instrument_snapshot"] for row in records.sessions if row["id"] == str(session_id))
    resolved = resolve_session_binding(instrument)
    facts = check_facts(resolved.rubric, 1, resolved.facts[1], facts_overlay(resolved.rubric.binding))
    evidence = cards_evidence(instrument, records, facts)
    debrief = served[1]["debrief"]
    cards = {section["key"]: {"did_well": section["did_well"], "improve": section["improve"]}
             for section in debrief["fluency_sections"]}
    messages = _messages(records.workspace_messages)
    events = sorted(records.events, key=lambda row: row["stream_position"])
    final_files = _final_files(evidence["final_files"], records.artifact_revisions)
    sources = [{**source, "version": score.task_family_version}
               for source in feedback_sources(evidence["sources"], facts)]
    wording = steps_wording(
        unit_wording(instrument),
        library_questions=resolved.library_questions,
        library_phrases=resolved.library_phrases,
    )
    moves = _card_moves(cards, wording.questions)
    any_time = resolved.rubric.description_any_time
    for move in moves:
        move.update(feedback_step_constraints(move["move_id"], facts, rubric=resolved.rubric))
        if move["move_id"] == "dil_5":
            prepared = prepare_session(records, rubric=resolved.rubric, effective=facts,
                                       dimension_order=tuple(cards))
            revisions = {row["revision_uuid"]: row["revision_id"] for row in prepared.parsed["final"]}
            groups = prepared.context["code_facts"]["mns_final_acts"]
            move.update(affected_files(evidence, revisions, {act for group in groups.values() for act in group}))
    if any(move["move_id"] in FINAL_READ_STEPS for move in moves):
        review = _final_review(final_reads(records, facts=resolved.facts[1], rubric=resolved.rubric), final_files)
        for move in moves:
            if move["move_id"] in FINAL_READ_STEPS:
                move["final_review"] = review
    bundle = dict(
        version=STEPS_CHAT_VERSION, rule_version=score.scorer_version, task_version=score.task_family_version,
        task_prompt=evidence["task_prompt"], feedback_labels=evidence["feedback_labels"], messages=messages,
        sources=sources, final_files=final_files, revisions=_revisions(records, messages, sources, final_files),
        events=[dict(event_type=row["event_type"], occurred_at=_time(row).isoformat(),
                     payload={key: value for key, value in (row.get("payload") or {}).items() if key in EVENT_KEYS})
                for row in events if row["event_type"] in EVENT_TYPES],
        moves=moves,
        # A subset report (L760) shows no overall, so the chat gets none.
        scores={**{section["key"]: {"shown": section["score_out_of_5"]} for section in debrief["fluency_sections"]},
                **({} if debrief["overall_score_out_of_5"] is None else
                   {"overall": {"shown": debrief["overall_score_out_of_5"]}})},
        served_feedback=None,
    )
    if any_time:
        bundle["description_any_time"] = True
    protection = feedback_protection(facts, rubric=resolved.rubric)
    if protection["markers"]:
        # Local checks only. Both reader projections select public fields explicitly.
        bundle["_protection"] = protection
    return {"feedback_bundle": bundle, "message_windows": _prompt_windows(messages, events, final_files), "cards": cards}


def _prompt_windows(messages: list[dict], events: list[dict], final_files: list[dict]) -> dict[str, dict]:
    """Snapshot the submitted files already changed by the AI at each request, in stream order."""
    candidates = {row["message_id"] for row in messages if row["role"] == "candidate" and row["body"] is not None}
    windows = {}
    changed: set[str] = set()
    for event in events:
        kind = event["event_type"]
        if kind == "session_submitted":
            break
        payload = event.get("payload") or {}
        if kind == "changeset_applied":
            try:
                changed.update(row["artifact_id"] for row in payload["revisions"])
            except KeyError, TypeError:
                raise ValueError("feedback_chat_steps_changeset_invalid") from None
        elif kind == "workspace_message_appended" and payload.get("message_id") in candidates:
            windows[payload["message_id"]] = {
                "ai_changed_files": sorted(f["slot_id"] for f in final_files if f["artifact_id"] in changed),
                "window": "later" if changed else "setup",
            }
    return windows


def _card_moves(cards: dict[str, dict], questions: Mapping[str, str]) -> list[dict[str, Any]]:
    """The card steps as chat moves. ``questions`` is the session's step wording (steps_wording)."""
    moves = []
    for dimension, card in cards.items():
        for made, lines in ((True, card["did_well"]), (False, card["improve"])):
            for line in lines:
                if line["line_id"] not in questions:
                    raise ValueError("feedback_chat_steps_question_missing")
                moves.append(dict(move_id=line["line_id"], dimension=dimension, made=made,
                                  quote=line["quote"] if made else None, rule=questions[line["line_id"]]))
    return moves


def _final_review(reads: dict[str, list[str]], final_files: list[dict]) -> dict[str, list[str]]:
    """List each final read once, in order, keyed by the final file's slot."""
    slots = {item["revision_id"]: item["slot_id"] for item in final_files}
    if not reads.keys() <= slots.keys():
        raise ValueError("feedback_chat_steps_final_review_unmatched")
    if any(kind not in FINAL_ACTS for kinds in reads.values() for kind in kinds):
        raise ValueError("feedback_chat_steps_final_act_unknown")
    return {slots[revision]: list(dict.fromkeys(FINAL_ACTS[kind] for kind in kinds)) for revision, kinds in reads.items()}


def _messages(rows: list[dict]) -> list[dict[str, Any]]:
    # A starting suggestion is a platform message, not the person's; a question carries its options; an answer names
    # its question and how it was given.
    messages: list[dict[str, Any]] = []
    for row in sorted(rows, key=lambda row: row["seq"]):
        metadata = row.get("metadata") or {}
        if row["role"] not in ("candidate", "assistant") or metadata.get("interaction_type") == "starting_suggestion":
            continue
        message = dict(message_id=row["message_id"], role=row["role"], body=row["body"], note=None,
                       created_at=_time(row).isoformat(), order=len(messages))
        if row["role"] == "assistant" and metadata.get("question"):
            message["options"] = [{key: option[key] for key in ("label", "description") if option.get(key) is not None}
                                  for option in metadata["question"]["options"]]
        if row["role"] == "candidate" and metadata.get("interaction_type") == "question_answer":
            selected = metadata.get("selected_option_id")
            message["answers"] = metadata.get("question_message_id")
            message["answer_kind"] = "clicked_option" if isinstance(selected, str) and selected else "typed_answer"
        messages.append(message)
    return messages


def _final_files(items: list[dict], revisions: list[dict]) -> list[dict[str, Any]]:
    by_id = {row["revision_id"]: row for row in revisions}
    files = []
    for item in items:
        row = by_id.get(item["revision_id"])
        if row is None or row["content"] is None:
            raise ValueError("feedback_chat_steps_final_file_missing")
        final = dict(slot_id=item["slot_id"], artifact_id=row["artifact_id"], revision_id=item["revision_id"],
                     text=document_text(row["content"], metadata=row.get("metadata")))
        if "system_set_fields" in item:
            final["system_set_fields"] = item["system_set_fields"]
        files.append(final)
    return files


def _revisions(records: Any, messages: list[dict], sources: list[dict], final_files: list[dict]) -> list[dict[str, Any]]:
    """Bound the evidence, then attribute only changed words in the visible document."""
    try:
        projected = bounded_evidence(messages, records.events, records.artifact_revisions, [],
                                     task_prompt="", final_response="", items=[])[2]
    except ScoringEvidenceOverflow:
        raise ValueError("feedback_chat_steps_evidence_overflow") from None
    added = {row["revision_id"]: row["added_lines"] for row in projected if "added_lines" in row}
    by_id = {row["revision_id"]: row for row in records.artifact_revisions}
    texts = {source["text"]: source["source_id"] for source in sources}
    texts.update({item["text"]: item["revision_id"] for item in final_files})
    rows = []
    for revision in sorted(records.artifact_revisions, key=_time):
        actor = revision["created_by_actor"]
        if actor != "candidate" and not (actor == "assistant" and revision.get("created_from_changeset_id")):
            continue
        if revision["content"] is None:
            raise ValueError("feedback_chat_steps_revision_purged")
        row = {key: revision.get(key) for key in ("revision_id", "artifact_id", "parent_revision_id", "created_by_actor")}
        row["created_at"] = _time(revision).isoformat()
        row.update(feedback_field_limits(revision))
        content = document_text(revision["content"], metadata=revision.get("metadata"))
        if content in texts:
            row["content_ref"] = texts[content]
        else:
            row["content"] = content
            texts[content] = revision["revision_id"]
        if revision["revision_id"] in added:
            row["added_lines"] = added[revision["revision_id"]]
            if row["added_lines"] and row["parent_revision_id"] is not None:
                parent = by_id[row["parent_revision_id"]]
                if parent["content"] is None:
                    row["added_lines"] = ""
                else:
                    before = document_text(parent["content"], metadata=parent.get("metadata"))
                    row["added_lines"], retained = feedback_edit_evidence(before, content)
                    if retained:
                        row["_retained"] = retained
        rows.append(row)
    return rows
