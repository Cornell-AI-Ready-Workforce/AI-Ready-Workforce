"""Rater packets for the human reference set (rater guide §1, §6, §7, §8).

One Markdown file per session: the brief, the starting deliverables, the trace in order with
act ids, and the final deliverables. A packet leaves out the arm, scores, self-ratings,
reflections, reports, feedback and the other task. Participant text is copied exactly, inside
code fences; feedback text the person repeats in Task 2 is replaced by FEEDBACK_MARK.
"""

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from aiw_scoring.deck_text import deck_lines
from aiw_scoring.html_text import output_markdown, source_text
from aiw_scoring.packet_pictures import text_lines

if TYPE_CHECKING:
    from aiw_scoring.archive import Snapshot

MISSING = "MISSING"
# The primary source label (L518): a binding may name another, as deck-smoke does.
SOURCE_LABEL = "Request email"
FEEDBACK_MARK = "[feedback shown]"
# A Task 2 span counts as repeated feedback when at least FEEDBACK_MIN_WORDS consecutive words
# are covered by NGRAM-word sequences from the person's Task 1 report or feedback chat that
# are not also in the person's own Task 1 work or in the scenario documents. On the snapshot,
# shorter matches occur in the Control arm too, which never saw its cards.
NGRAM = 6
FEEDBACK_MIN_WORDS = 10
# Report fields shown to the person; quotes of the person's own words are left out.
REPORT_FIELDS = ("cards", "top_tip", "summary", "standout")
REPORT_SKIP_KEYS = frozenset({"quote", "quote_ref", "move_id", "line_id", "plan_item_id"})
SEED_REASONS = frozenset({"system_seed", "import"})
# The apps/api scoring text of each HTML content mode (FormatSpec.scoring_text).
HTML_TEXT = {"output_html_v1": output_markdown, "source_html_v1": source_text}
WORD = re.compile(r"[A-Za-z0-9']+")
LEGEND = (
    "Ids: M person message; P platform prompt sent with one tap; A AI message or AI change; "
    "R deliverable revision; F person file event; D person deliverable choice; "
    "C person stop of an AI reply that the AI answered later; "
    "X AI turn that did not complete; S submission. "
    "Times are minutes:seconds from the session start."
)


@dataclass
class Trace:
    session: dict[str, Any] | None = None
    events: list[dict[str, Any]] = field(default_factory=list)
    messages: dict[str, dict[str, Any]] = field(default_factory=dict)
    artifacts: dict[str, dict[str, Any]] = field(default_factory=dict)
    revisions: dict[str, dict[str, Any]] = field(default_factory=dict)
    changesets: dict[str, dict[str, Any]] = field(default_factory=dict)
    context_items: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class PacketStats:
    words: int = 0
    missing: Counter = field(default_factory=Counter)
    feedback_spans: int = 0
    after_submit: int = 0
    unplaced_revisions: int = 0
    ai_turns: int = 0
    dead_turns: Counter = field(default_factory=Counter)
    recovered_turns: int = 0
    session_class: str = "clean"
    ai_output: bool = False
    cancel_wait_fallbacks: int = 0


def load_traces(snapshot: Snapshot, session_ids: Iterable[str]) -> dict[str, Trace]:
    traces = {session_id: Trace() for session_id in session_ids}
    for row in snapshot.iter_records("raw", "sessions"):
        if row["id"] in traces:
            traces[row["id"]].session = row
    for row in snapshot.iter_records("raw", "events"):
        if row["session_id"] in traces:
            traces[row["session_id"]].events.append(row)
    keyed = (
        ("workspace_messages", "messages", "message_id"),
        ("artifacts", "artifacts", "artifact_id"),
        ("artifact_revisions", "revisions", "revision_id"),
        ("changesets", "changesets", "changeset_id"),
        ("workspace_context_items", "context_items", "context_item_id"),
    )
    for record_class, attribute, key in keyed:
        for row in snapshot.iter_records("raw", record_class):
            if row["session_id"] in traces:
                getattr(traces[row["session_id"]], attribute)[row[key]] = row
    for trace in traces.values():
        trace.events.sort(key=lambda event: event["stream_position"])
    return traces


def _grams(text: str) -> set[tuple[str, ...]]:
    words = [match.group().lower() for match in WORD.finditer(text)]
    return {tuple(words[i : i + NGRAM]) for i in range(len(words) - NGRAM + 1)}


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            if key not in REPORT_SKIP_KEYS:
                yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _trace_text(trace: Trace) -> Iterable[str]:
    for message in trace.messages.values():
        yield message["body"] or ""
    for revision in trace.revisions.values():
        yield "\n".join(content_lines(revision["content"], revision.get("metadata")))


def feedback_blocklists(
    snapshot: Snapshot, task1_of: dict[str, str], traces: dict[str, Trace]
) -> dict[str, set[tuple[str, ...]]]:
    """Task 2 session id -> word sequences from the person's Task 1 report and feedback chat,
    minus those in the person's own Task 1 messages and revisions or in any scenario seed."""
    task1_ids = set(task1_of.values())
    feedback: dict[str, set] = defaultdict(set)
    for score in snapshot.iter_records("derived", "scores"):
        if score["session_id"] in task1_ids:
            record = score["session_record"] or {}
            for name in REPORT_FIELDS:
                for text in _strings(record.get(name)):
                    feedback[score["session_id"]] |= _grams(text)
    for row in snapshot.iter_records("derived", "feedback_chat_messages"):
        if row["session_id"] in task1_ids and row["role"] == "assistant" and row["text"]:
            feedback[row["session_id"]] |= _grams(row["text"])
    seeds = set()
    for trace in traces.values():
        for revision in trace.revisions.values():
            if revision["creation_reason"] in SEED_REASONS:
                seeds |= _grams(
                    "\n".join(content_lines(revision["content"], revision.get("metadata")))
                )
    blocklists = {}
    for task2_id, task1_id in task1_of.items():
        own = set().union(*(_grams(text) for text in _trace_text(traces[task1_id])))
        blocklists[task2_id] = feedback[task1_id] - own - seeds
    return blocklists


def strip_feedback(text: str, blocked: set[tuple[str, ...]]) -> tuple[str, int]:
    """Replace each run of FEEDBACK_MIN_WORDS or more covered words with FEEDBACK_MARK."""
    tokens = list(WORD.finditer(text))
    words = [token.group().lower() for token in tokens]
    covered = [False] * len(words)
    for i in range(len(words) - NGRAM + 1):
        if tuple(words[i : i + NGRAM]) in blocked:
            covered[i : i + NGRAM] = [True] * NGRAM
    spans, start = [], None
    for i, flag in enumerate([*covered, False]):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            if i - start >= FEEDBACK_MIN_WORDS:
                spans.append((tokens[start].start(), tokens[i - 1].end()))
            start = None
    for begin, end in reversed(spans):
        text = text[:begin] + FEEDBACK_MARK + text[end:]
    return text, len(spans)


def content_lines(content: Any, metadata: dict | None = None) -> list[str]:
    """Plain lines of a revision: deck HTML, the scoring text of output_html_v1 and
    source_html_v1 (html_text), document_v1 blocks or plain text."""
    mode = (metadata or {}).get("content_mode")
    if mode == "deck_html_v1":
        if not isinstance(content, str):
            raise ValueError("deck revision content must be HTML text")
        return deck_lines(content)
    if mode in HTML_TEXT:
        if not isinstance(content, str):
            raise ValueError(f"{mode} revision content must be HTML text")
        return HTML_TEXT[mode](content).split("\n")
    if isinstance(content, str):
        return text_lines(content, metadata)
    lines, number, last = [], 0, None
    for block in content["blocks"]:
        kind, text = block["block_type"], block["text"] or ""
        attributes = block["attributes"] or {}
        if kind == "list_item" and attributes.get("list_type") == "ordered":
            key = ("ordered", attributes.get("level", 0))
            number = number + 1 if last == key else 1
            last = key
            prefix = "  " * attributes.get("level", 0) + f"{number}. "
        else:
            last = None
            if kind == "list_item":
                prefix = "  " * attributes.get("level", 0) + "- "
            elif kind == "heading":
                prefix = "#" * attributes.get("level", 1) + " "
            elif kind == "email_header":
                prefix = f"{attributes['field']}: "
            elif kind == "divider":
                prefix = "---"
            elif kind == "paragraph":
                prefix = ""
            else:
                raise ValueError(f"unknown block type {kind!r}")
        lines.extend((prefix + text).split("\n"))
    return lines


def fenced(text: str, info: str = "text") -> str:
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{info}\n{text}\n{fence}"


def _clock(start: datetime, at: str) -> str:
    seconds = max(0, int((datetime.fromisoformat(at) - start).total_seconds()))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def _wait(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 120:
        return f"{seconds} s"
    if seconds >= 3600:
        return f"{round(seconds / 60)} min"
    return f"{seconds // 60} min {seconds % 60} s"


# Ordinary trace entries after submission are omitted; eligible dead-turn markers are clamped.
ENTRY_EVENTS = frozenset(
    {
        "workspace_message_appended",
        "changeset_applied",
        "artifact_revision_saved",
        "artifact_revision_restored",
        "workspace_artifact_viewed",
        "context_added_to_chat",
        "context_removed",
    }
)
SUBMIT_REASONS = {
    "candidate_submit": "Submitted by the person",
    "time_expired_freeze": "Closed by the platform at the time limit",
    "run_closed_freeze": "Closed by the platform when the run closed",
}


def _is_entry(event: dict[str, Any]) -> bool:
    payload = event["payload"] or {}
    if event["event_type"] == "workspace_artifact_opened":
        return payload.get("trigger") == "candidate"
    if event["event_type"] == "workspace_deliverable_selection_changed":
        return event["actor"] == "candidate"
    return event["event_type"] in ENTRY_EVENTS


def render_packet(
    trace: Trace,
    session_id: str,
    task: int,
    dimension_order: str,
    facts_sheet: str,
    blocked: set[tuple[str, ...]] | None,
    source_label: str = SOURCE_LABEL,
    protected_facts: dict | None = None,
) -> tuple[str, PacketStats]:
    """Markdown packet and its counts. `blocked` is the feedback blocklist of a Task 2 session
    (None for Task 1)."""
    # _Packet moved to packet_builder (file size cap); it imports this module's helpers.
    from aiw_scoring.packet_builder import _Packet

    packet = _Packet(trace, blocked, source_label, protected_facts)
    return packet.render(session_id, task, dimension_order, facts_sheet), packet.stats
