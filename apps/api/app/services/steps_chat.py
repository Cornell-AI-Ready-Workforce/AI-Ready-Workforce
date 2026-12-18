"""The feedback chat of a steps_v1 (AI Fluency Scorer) Task 1 session (L504).

The chat sends STEPS_CHAT_PROMPT: the LIVE chat prompt (feedback_chat.CHAT_PROMPT) with the steps edits below, the L547
count word ("both" or "all" final documents), and every other line unchanged. Its data comes from steps records:
- moves are the steps of the writer B cards the person saw, read from the served instance whose run the chat reads
  (L161). A did-well step is made, with its card quote; a card's next step is not made. rule is the step's plain
  question (L504). A final-read step (dil_6, dil_7) carries final_review from the scorer's final_file_access acts.
- the brief, labels and sources are the card writer evidence (steps_scoring.cards_evidence); final_files add the text
  of each submitted revision.
- messages, revisions and events come from the export rows of the scorer packet (steps_records.steps_packet_inputs).
The AI Fluency Scorer has no plan items (L489), no judges and no prompt labels. The bundle keeps them empty for the
LIVE reply checks. The model neither reads nor supplies plan item IDs.
Every refusal raises ValueError with a code; feedback_chat returns it as a 409.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from aiw_scoring.engine_api import final_reads

from app.services.feedback_assistant import feedback_reader_input
from app.services.feedback_chat import CHAT_PROMPT
from app.services.feedback_labels import feedback_labels_for_bundle, render_feedback_labels
from app.services.feedback_prompts import STEPS_CHAT_VERSION, edit_steps_prompt, uses_steps_evidence
from app.services.scoring import ScoringEvidenceOverflow
from app.services.session_evidence import _time, bounded_evidence, document_text
from app.services.steps_binding import resolve_session_binding, unit_wording
from app.services.steps_records import StepsRecordsError, steps_packet_inputs
from app.services.steps_scoring import cards_evidence
from app.services.steps_wording import steps_wording

EVENT_TYPES = {"workspace_artifact_opened", "artifact_revision_saved"}
EVENT_KEYS = {"artifact_id", "revision_id", "actor_type", "trigger"}
# Opens the final version of at least one, or of every, AI-changed file: the steps that the scorer decides from the
# final_file_access code rule (diligence.coverage.txt items 6 and 7).
FINAL_READ_STEPS = ("dil_6", "dil_7")
# The LIVE final_review names: a person edit or restore of the final file is a save.
FINAL_ACTS = {"opened": "opened", "viewed": "viewed", "person_edit": "saved", "person_restore": "saved"}
# The steps copy of the LIVE chat prompt (L547 adds the count word). Each edit names the start of exactly one LIVE line: the
# full new line replaces it, and None removes it.
STEPS_PROMPT_EDITS: tuple[tuple[str, str | None], ...] = (
    ("Work in this order.",
     "Work in this order. Decide which branch the question falls in. For an in-scope question, find the card line, move or fact it asks about. Find the message or edit and the AI reply around it. Explain the condition that applied, with the shortest quote that shows it."),
    ("Explain each score,",
     "Explain each score and label as the record gives it. When the evidence raises a doubt about one, flag it as the next rules say."),
    ("Take the order of events from final_review,",
     "Take the order of events from final_review, the message windows or a quoted text. When none of them gives the "
     "order, state what happened and leave out when it happened."),
    ("Some sources show only",
     "Some sources show only their title as their text. The person can open them, but you see only the title. When a card line, another source or an AI message states the reason a step was missed, give that reason with its quote. For a part of the reason that none of them states, name the title-only source and say that this part may be there. Take every rule, value and name you state from text you can see. The person can open every source, so point them to the source that holds a detail."),
    ("When a source contradicts a card line,",
     "When a source contradicts a card line: state the fact from the source with its exact quote and set review_kind "
     "source_fact. Set flagged_move_id to the step the card line is about. When the fact concerns no step, state it and "
     "leave review_kind null. Put the source fact and its quote next to what the card says; the flag carries the doubt "
     "to the research team. The system adds the flag sentence after your answer; do not write it yourself."),
    ("Plan item:", None),
    ("Judge's detail:", None),
    ("Final review:",
     "Final review: final_review on the step dil_6 or dil_7. For each file the AI changed, it lists what the person did "
     "with that file after the AI's last change to it and before submitting: opened, viewed or saved, in the order they "
     "happened. An empty list means the record shows no such act for that file."),
    ("Window:", "Window: setup marks messages before the first AI file change. The value later marks messages after it. A chat reply alone keeps the window at setup."),
    ("title_only_source, right:",
     "title_only_source, right: answer \"Your schedule lists Mr. Lee as a judge. I can see only the title of the Judges sheet. Check that sheet for a rule about who can judge.\" evidence_refs: the schedule span that names Mr. Lee."),
    ("final_review, right (one document read again):",
     'final_review, right (one document read again): answer "After the AI\'s last change, you opened the plan again '
     'but not the email. This move needs {both_or_all} final documents read again before you submit."'),
    ("example request, right:",
     'example request, right: answer "A message earns this step when it names a value and the source to check it '
     'against." suggestion: move_id dil_9, kind message, message "The plan lists 14 tables. Check that against the '
     'booking sheet."'),
)


STEPS_CHAT_PROMPT = edit_steps_prompt(CHAT_PROMPT, (
    *STEPS_PROMPT_EDITS, ("flagged_plan_item_id:", None), ("Both ids", None),
))
_CHAT_WITH_ITEM_SLOT = edit_steps_prompt(CHAT_PROMPT, (
    *STEPS_PROMPT_EDITS, ("flagged_plan_item_id:", "flagged_plan_item_id: set it to null in every reply."),
))


def chat_system_message(bundle) -> str:
    prompt = STEPS_CHAT_PROMPT if uses_steps_evidence(bundle) else _CHAT_WITH_ITEM_SLOT
    return render_feedback_labels(prompt, feedback_labels_for_bundle(bundle))


def tip_kind(move_id: str) -> str:
    """A tip on a final-read step is an action in the workspace; every other tip is a message to the AI."""
    return "action" if move_id in FINAL_READ_STEPS else "message"


def steps_reader_input(bundle: dict[str, Any], served_text: str, cards: dict) -> dict[str, Any]:
    """Project the served lines without altering the saved feedback. Final reads already carry final_review."""
    served = {"text": served_text, "cards": cards}
    data = feedback_reader_input({**bundle, "served_feedback": served}, reader="chat")
    if uses_steps_evidence(bundle):
        for card in data["served_feedback"]["cards"].values():
            for line in card.get("did_well", []) + card.get("improve", []):
                line.pop("plan_item_id", None)
    return {key: value for key, value in data.items() if key not in ("plan_items", "judges", "prompt_labels")}


def steps_chat_record(score: Any, *, tenant_id: str, session_id: Any, served: tuple[dict, dict]) -> dict[str, Any]:
    """The chat record of a steps_v1 score: feedback_bundle, the message windows and the cards the person saw."""
    try:
        records, _ = steps_packet_inputs(tenant_id=tenant_id, session_id=str(session_id))
    except StepsRecordsError as error:
        raise ValueError(str(error)) from None
    instrument = next(row["instrument_snapshot"] for row in records.sessions if row["id"] == str(session_id))
    resolved = resolve_session_binding(instrument)
    evidence = cards_evidence(instrument, records, resolved.facts[1])
    debrief = served[1]["debrief"]
    cards = {section["key"]: {"did_well": section["did_well"], "improve": section["improve"]}
             for section in debrief["fluency_sections"]}
    messages = _messages(records.workspace_messages)
    events = sorted(records.events, key=lambda row: row["stream_position"])
    final_files = _final_files(evidence["final_files"], records.artifact_revisions)
    sources = [{**source, "version": score.task_family_version} for source in evidence["sources"]]
    moves = _card_moves(cards, steps_wording(unit_wording(instrument)).questions)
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
        moves=moves, prompt_labels=[], plan_items=[], judges={},
        scores={**{section["key"]: {"shown": section["score_out_of_5"]} for section in debrief["fluency_sections"]},
                "overall": {"shown": debrief["overall_score_out_of_5"]}},
        served_feedback=None,
    )
    return {"feedback_bundle": bundle, "scoring_evidence": _prompt_windows(messages, events), "cards": cards}


def _prompt_windows(messages: list[dict], events: list[dict]) -> dict[str, list[str]]:
    """Match the scorer's trace in stream order. Only changeset_applied emits AI revision entries."""
    candidates = {row["message_id"] for row in messages if row["role"] == "candidate" and row["body"] is not None}
    setup: list[str] = []
    later: list[str] = []
    window = setup
    for event in events:
        kind = event["event_type"]
        if kind == "session_submitted":
            break
        payload = event.get("payload") or {}
        if kind == "changeset_applied" and payload.get("revisions"):
            window = later
        elif kind == "workspace_message_appended" and payload.get("message_id") in candidates:
            window.append(payload["message_id"])
    return {"setup_prompt_ids": setup, "later_prompt_ids": later}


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
    """final_review as the LIVE chat builds it: each act once, in order, keyed by the final file's slot."""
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
        files.append(dict(slot_id=item["slot_id"], artifact_id=row["artifact_id"], revision_id=item["revision_id"],
                          text=document_text(row["content"], metadata=row.get("metadata"))))
    return files


def _revisions(records: Any, messages: list[dict], sources: list[dict], final_files: list[dict]) -> list[dict[str, Any]]:
    """The person's edits and the AI's change set outputs. added_lines come from session_evidence.bounded_evidence."""
    try:
        projected = bounded_evidence(messages, records.events, records.artifact_revisions, [],
                                     task_prompt="", final_response="", items=[])[2]
    except ScoringEvidenceOverflow:
        raise ValueError("feedback_chat_steps_evidence_overflow") from None
    added = {row["revision_id"]: row["added_lines"] for row in projected if "added_lines" in row}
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
        content = document_text(revision["content"], metadata=revision.get("metadata"))
        if content in texts:
            row["content_ref"] = texts[content]
        else:
            row["content"] = content
            texts[content] = revision["revision_id"]
        if revision["revision_id"] in added:
            row["added_lines"] = added[revision["revision_id"]]
        rows.append(row)
    return rows
