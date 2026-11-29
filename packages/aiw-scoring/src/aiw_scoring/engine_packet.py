"""Engine packet renderer: one session's platform rows to packet.md (survey gap G1, gate K1).

The legacy renderer (packets.py, dead_turns.py, deck_text.py) reads a snapshot folder. This
module takes the rows of the survey Q2 data contract, rebuilds the legacy Trace and calls the
legacy renderer, so the bytes stay equal. The Task 2 feedback mask reuses
packets.feedback_blocklists on an explicit Task 1 context.
"""

from dataclasses import dataclass
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, NamedTuple, cast

from aiw_scoring.packets import (
    SOURCE_LABEL,
    PacketStats,
    Trace,
    feedback_blocklists,
)
from aiw_scoring.packets import render_packet as legacy_render_packet

if TYPE_CHECKING:
    from aiw_scoring.archive import Snapshot

Row = dict[str, Any]
TABLES = (
    "events",
    "workspace_messages",
    "artifacts",
    "artifact_revisions",
    "changesets",
    "workspace_context_items",
)
# Trace key for the cohort seed revisions in the mask input. Session ids are UUIDs.
SEED_TRACE = "cohort-seed-revisions"


@dataclass(frozen=True)
class SessionRecords:
    """One session's rows, in export order. `sessions` holds 0 or 1 session row."""

    session_id: str
    task: int
    person_key: str
    sessions: list[Row]
    events: list[Row]
    workspace_messages: list[Row]
    artifacts: list[Row]
    artifact_revisions: list[Row]
    changesets: list[Row]
    workspace_context_items: list[Row]


@dataclass(frozen=True)
class Task1Context:
    """What the Task 2 feedback mask reads.

    `session_record` is the Task 1 report (served derived scores row), or None when there is none.
    `feedback_chat_messages` holds the Task 1 feedback chat rows. `seed_revisions` holds the
    artifact_revisions rows of the other sessions in the scoring cohort; the mask keeps those
    with a seed creation_reason. The Task 1 and Task 2 rows always count as cohort rows.
    """

    session_record: Row | None
    feedback_chat_messages: list[Row]
    trace: SessionRecords
    seed_revisions: list[Row]
    provenance: Row | None = None


class Packet(NamedTuple):
    """packet.md text and the legacy stats the build wrote to index.csv."""

    text: str
    stats: PacketStats

    def index_fields(self) -> dict[str, Any]:
        """The index.csv packet columns, as study1_rescore_build.build writes them.

        Copied on purpose: build computes these inline while it writes the whole index.
        The removed step_scorer_prepare.prepare required session_class; code_facts reads it.
        """
        stats = self.stats
        return dict(
            word_count=stats.words,
            ai_turns=stats.ai_turns,
            dead_turns=sum(stats.dead_turns.values()),
            recovered_turns=stats.recovered_turns,
            ai_output=stats.ai_output,
            ai_failure=stats.session_class in {"no_output", "output_then_failure"},
            session_class=stats.session_class,
        )


def _trace(records: SessionRecords) -> Trace:
    if len(records.sessions) > 1:
        raise ValueError("session_row_not_unique")
    if any(row["id"] != records.session_id for row in records.sessions) or any(
        row["session_id"] != records.session_id for name in TABLES for row in getattr(records, name)
    ):
        raise ValueError("record_session_mismatch")
    # Same keys, duplicate handling and stable event sort as packets.load_traces, which reads
    # a snapshot and so cannot take rows.
    return Trace(
        session=records.sessions[0] if records.sessions else None,
        events=sorted(records.events, key=lambda event: event["stream_position"]),
        messages={row["message_id"]: row for row in records.workspace_messages},
        artifacts={row["artifact_id"]: row for row in records.artifacts},
        revisions={row["revision_id"]: row for row in records.artifact_revisions},
        changesets={row["changeset_id"]: row for row in records.changesets},
        context_items={row["context_item_id"]: row for row in records.workspace_context_items},
    )


def _blocked(records: SessionRecords, trace: Trace, task1: Task1Context) -> set[tuple[str, ...]]:
    first = task1.trace
    if first.task != 1 or first.person_key != records.person_key:
        raise ValueError("task1_context_mismatch")
    if any(row["session_id"] != first.session_id for row in task1.feedback_chat_messages):
        raise ValueError("record_session_mismatch")
    rows = {
        ("derived", "scores"): [
            {"session_id": first.session_id, "session_record": task1.session_record}
        ],
        ("derived", "feedback_chat_messages"): task1.feedback_chat_messages,
    }
    snapshot = SimpleNamespace(iter_records=lambda kind, name: iter(rows[kind, name]))
    traces = {
        first.session_id: _trace(first),
        records.session_id: trace,
        SEED_TRACE: Trace(revisions={str(i): row for i, row in enumerate(task1.seed_revisions)}),
    }
    masks = feedback_blocklists(
        cast("Snapshot", snapshot), {records.session_id: first.session_id}, traces
    )
    return masks[records.session_id]


def render_packet(
    records: SessionRecords,
    *,
    dimension_order: str,
    facts_label: str,
    task1: Task1Context | None = None,
    source_label: str = SOURCE_LABEL,
    protected_facts: dict | None = None,
) -> Packet:
    """packet.md text and stats, equal to the legacy render of the same rows.

    Task 2 needs `task1`.
    """
    if records.task == 2 and task1 is None:
        raise ValueError("task2_requires_task1_context")
    if records.task != 2 and task1 is not None:
        raise ValueError("task1_context_requires_task2")
    trace = _trace(records)
    blocked = _blocked(records, trace, task1) if task1 is not None else None
    text, stats = legacy_render_packet(
        trace,
        records.session_id,
        records.task,
        dimension_order,
        facts_label,
        blocked,
        source_label,
        protected_facts,
    )
    return Packet(text, stats)
