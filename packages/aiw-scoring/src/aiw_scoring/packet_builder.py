"""The rater packet builder of packets.render_packet, split from packets.py (file size cap)."""

import difflib
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

from aiw_scoring.dead_turns import (
    DeadTurn,
    detect_dead_turns,
    first_output_position,
    session_class,
)
from aiw_scoring.deck_text import deck_diff_lines
from aiw_scoring.packet_quotes import attachment_entry, context_entry, is_entry
from aiw_scoring.packets import (
    LEGEND,
    MISSING,
    SEED_REASONS,
    SOURCE_LABEL,
    SUBMIT_REASONS,
    PacketStats,
    Trace,
    _clock,
    _wait,
    content_lines,
    fenced,
    strip_feedback,
)


class _Packet:
    """Builds one packet. Ids are assigned in trace order, one counter per prefix."""

    def __init__(
        self,
        trace: Trace,
        blocked: set[tuple[str, ...]] | None,
        source_label: str = SOURCE_LABEL,
        protected_facts: dict | None = None,
    ) -> None:
        self.trace = trace
        self.protected = protected_facts or {}
        self.source_label = source_label
        self.blocked = blocked
        self.stats = PacketStats()
        self.stats.ai_turns, self.dead_turns = detect_dead_turns(trace.events)
        self.stats.dead_turns = Counter(turn.kind for turn in self.dead_turns)
        self.stats.recovered_turns = sum(
            turn.recovered for turn in self.dead_turns if not turn.started_after_submission
        )
        self.stats.cancel_wait_fallbacks = sum(turn.wait_fallback for turn in self.dead_turns)
        first_output = first_output_position(trace.events)
        self.stats.ai_output = first_output is not None
        self.stats.session_class = session_class(self.dead_turns, first_output)
        self.counters: Counter = Counter()
        self.revision_ids: dict[str | None, str] = {}
        self.message_ids: dict[str | None, str] = {}
        self.option_labels: dict[tuple[str | None, str | None], str] = {}
        policy = (trace.session or {}).get("policy") or {}
        self.brief = policy.get("cowork_brief") or {}
        self.labels = {d["key"]: d["label"] for d in self.brief.get("deliverables") or []}

    def next_id(self, prefix: str) -> str:
        self.counters[prefix] += 1
        return f"{prefix}{self.counters[prefix]}"

    def missing(self, what: str) -> str:
        self.stats.missing[what.split(" ")[0]] += 1
        return f"{MISSING}: {what}"

    def title(self, artifact_id: str | None) -> str:
        artifact = self.trace.artifacts.get(artifact_id or "")
        return artifact["title"] if artifact else self.missing(f"document {artifact_id}")

    def shown(self, revision_id: str | None, artifact_id: str | None) -> str:
        """', showing R4' for a deliverable revision; nothing for a source document."""
        if revision_id in self.revision_ids:
            return f", showing {self.revision_ids[revision_id]}"
        artifact = self.trace.artifacts.get(artifact_id or "") or {}
        if artifact.get("status") == "source":
            return ""
        return ", " + self.missing(f"revision {revision_id} is not earlier in the trace")

    def revision_body(self, revision_id: str, full: bool = False) -> str:
        revision = self.trace.revisions.get(revision_id)
        if revision is None:
            return self.missing(f"revision {revision_id} is not in artifact_revisions")
        if revision["content"] is None:
            return self.missing(f"revision {revision_id} content was purged")
        after = content_lines(revision["content"], revision.get("metadata"))
        if full:
            return fenced("\n".join(after))
        before: list[str] = []
        note = ""
        parent_id = revision["parent_revision_id"]
        if parent_id:
            parent = self.trace.revisions.get(parent_id)
            if parent is None or parent["content"] is None:
                note = self.missing(f"parent {parent_id} content; diff from empty") + "\n\n"
            else:
                before = content_lines(parent["content"], parent.get("metadata"))
        if (revision.get("metadata") or {}).get("content_mode") == "deck_html_v1":
            lines = deck_diff_lines(before, after)
        else:
            lines = list(difflib.unified_diff(before, after, lineterm="", n=1))[2:]
        return note + (fenced("\n".join(lines), "diff") if lines else "No text change.")

    def revision_entry(self, revision_id: str, at: str, label: str) -> str:
        rid = self.next_id("R")
        self.revision_ids[revision_id] = rid
        revision = self.trace.revisions.get(revision_id) or {}
        title = self.title(revision.get("artifact_id"))
        number = revision.get("revision_number", "?")
        head = f"**{rid}** · {at} · {label} · {title} · version {number} · `{revision_id}`"
        return f"{head}\n\n{self.revision_body(revision_id)}"

    def message_entry(self, message_id: str, at: str) -> str:
        message = self.trace.messages.get(message_id)
        if message is None:
            return f"**?** · {at} · " + self.missing(f"message {message_id} body")
        metadata = message["metadata"] or {}
        kind = metadata.get("interaction_type")
        body = message["body"] or ""
        options = []
        if message["role"] == "assistant":
            mid, label = self.next_id("A"), "AI message"
            question = metadata.get("question")
            if isinstance(question, dict):
                label = "AI question"
                for option in question.get("options") or []:
                    self.option_labels[(message_id, option["id"])] = option["label"]
                    options.append(
                        f"- Option: {option['label']}: {option.get('description') or ''}"
                    )
        elif kind == "starting_suggestion":
            mid, label = self.next_id("P"), "Platform prompt sent with one tap"
        else:
            mid, label = self.next_id("M"), "Person message"
            if kind == "question_answer":
                asked = metadata.get("question_message_id")
                picked = self.option_labels.get((asked, metadata.get("selected_option_id")))
                label = f"Person answer to {self.message_ids.get(asked, '?')}"
                label += f", picked option: {picked}" if picked else ""
            if self.blocked:
                body, spans = strip_feedback(body, self.blocked)
                self.stats.feedback_spans += spans
        self.message_ids[message_id] = mid
        if message["role"] == "candidate" and metadata.get("open_artifact_path"):
            label += f" (open document: {metadata['open_artifact_path']})"
        parts = [f"**{mid}** · {at} · {label}", fenced(body)]
        if options:
            parts.append("\n".join(options))
        return "\n\n".join(parts)

    def dead_turn_entry(self, turn: DeadTurn, at: str) -> str:
        request_id = turn.started["payload"].get("request_message_id")
        request = self.message_ids.get(request_id)
        if request is None:
            request = "the person's message"
            self.stats.missing["message"] += 1
        saved = ", ".join(
            self.revision_ids.get(revision_id)
            or self.missing(f"revision {revision_id} is not earlier in the trace")
            for revision_id in turn.change_revision_ids
        )
        wait = _wait(turn.wait_seconds)
        if turn.kind == "cancelled" and turn.recovered:
            label = f"Person stopped the AI's reply to {request} after {wait}"
            if saved:
                label += f"; before the stop it saved {saved}"
            return f"**{self.next_id('C')}** · {at} · {label}"
        if turn.kind == "cancelled":
            reason = f"the person stopped the turn after {wait}"
        elif turn.kind == "failed":
            reason = f"turn failed after {wait}"
        else:
            reason = f"no reply arrived; last recorded step: {turn.last_step}"
        if saved:
            reason += f"; before that it saved {saved}"
        recovery = "a later AI turn completed" if turn.recovered else "no later AI turn completed"
        return (
            f"**{self.next_id('X')}** · {at} · AI did not reply to {request} ({reason}; {recovery})"
        )

    def entries(self, event: dict[str, Any], at: str) -> list[str]:
        kind, payload = event["event_type"], event["payload"] or {}
        if kind == "workspace_message_appended":
            return [self.message_entry(payload["message_id"], at)]
        if kind == "changeset_applied":
            changeset = self.trace.changesets.get(payload["changeset_id"])
            revisions = payload.get("revisions") or []
            titles = ", ".join(dict.fromkeys(self.title(r["artifact_id"]) for r in revisions))
            head = f"**{self.next_id('A')}** · {at} · AI change to {titles}"
            if changeset is None:
                head += "\n\n" + self.missing(f"changeset {payload['changeset_id']}")
            elif changeset["note"]:
                head += "\n\n" + fenced(changeset["note"])
            else:
                head += " (no note)"
            return [head] + [
                self.revision_entry(r["revision_id"], at, "AI revision") for r in revisions
            ]
        if kind == "artifact_revision_saved":
            return [self.revision_entry(payload["revision_id"], at, "Person edit saved")]
        if kind == "artifact_revision_restored":
            source = self.revision_ids.get(payload.get("restored_from_revision_id"), "?")
            label = f"Person restored the text of {source}"
            return [self.revision_entry(payload["revision_id"], at, label)]
        if kind == "workspace_artifact_opened":
            shown = self.shown(payload.get("revision_id"), payload.get("artifact_id"))
            text = f"Person opened {payload['title']}{shown}"
        elif kind == "workspace_artifact_viewed":
            title = self.title(payload.get("artifact_id"))
            shown = self.shown(payload.get("revision_id"), payload.get("artifact_id"))
            text = f"Person viewed {title} ({payload.get('view_mode')}){shown}"
        elif kind == "context_added_to_chat":
            return context_entry(self, payload, at)
        elif kind == "workspace_source_attached":
            return attachment_entry(self, payload, at)
        elif kind == "context_removed":
            text = "Person removed an attachment from the chat"
        elif kind == "workspace_deliverable_selection_changed":
            key = payload["deliverable_key"]
            label = self.labels.get(key, key)
            if payload["artifact_id"] is None:
                return [f"**{self.next_id('D')}** · {at} · Person cleared the {label}"]
            title = self.title(payload["artifact_id"])
            shown = self.shown(payload.get("artifact_revision_id"), payload.get("artifact_id"))
            return [f"**{self.next_id('D')}** · {at} · Person chose {title} as the {label}{shown}"]
        else:
            raise ValueError(f"no entry for event type {kind}")
        return [f"**{self.next_id('F')}** · {at} · {text}"]

    def primary_source(self, sources: list[dict[str, Any]]) -> tuple[str, dict[str, Any] | None]:
        """The primary source path and artifact: the source titled sources/<label>, else (as
        deck-smoke inputs/...) the source whose seed revision has the brief material id."""
        primary = self.brief.get("primary_source") or {}
        path = f"sources/{primary.get('label')}"
        found = next((a for a in sources if a["title"] == path), None)
        if found is None and primary.get("material_id"):
            seeded = {
                r["artifact_id"]
                for r in self.trace.revisions.values()
                if r["creation_reason"] == "system_seed"
                and (r.get("metadata") or {}).get("material_id") == primary["material_id"]
            }
            found = next((a for a in sources if a["artifact_id"] in seeded), None)
        return (found["title"] if found else path), found

    def sources(self) -> list[dict[str, Any]]:
        return sorted(
            (a for a in self.trace.artifacts.values() if a["status"] == "source"),
            key=lambda a: a["title"],
        )

    def brief_section(self) -> str:
        sources = self.sources()
        path, email = self.primary_source(sources)
        lines = [
            "## Brief",
            fenced(self.brief.get("objective") or self.missing("brief objective")),
            "Deliverables: " + "; ".join(self.labels.values()) + ".",
            "Sources: " + "; ".join(a["title"] for a in sources) + ".",
            f"### {self.source_label}: {path}",
        ]
        seed = email and next(
            (
                r
                for r in self.trace.revisions.values()
                if r["artifact_id"] == email["artifact_id"]
                and r["creation_reason"] == "system_seed"
            ),
            None,
        )
        lines.append(
            self.revision_body(seed["revision_id"], full=True)
            if seed
            else self.missing(f"{self.source_label.lower()} {path}")
        )
        return "\n\n".join(lines)

    def starting_section(self) -> str:
        lines = ["## Starting deliverables"]
        seeds = sorted(
            (r for r in self.trace.revisions.values() if r["creation_reason"] == "import"),
            key=lambda r: self.title(r["artifact_id"]),
        )
        for revision in seeds:
            rid = self.next_id("R")
            self.revision_ids[revision["revision_id"]] = rid
            title = self.title(revision["artifact_id"])
            lines.append(f"**{rid}** · {title} · starting template · `{revision['revision_id']}`")
            lines.append(self.revision_body(revision["revision_id"], full=True))
        return "\n\n".join(lines)

    def trace_section(self, start: datetime, submitted: dict[str, Any] | None) -> str:
        events = self.trace.events
        end = events.index(submitted) + 1 if submitted else len(events)
        self.stats.after_submit = sum(is_entry(event, self) for event in events[end:])
        failures = defaultdict(list)
        clamped = []
        for turn in sorted(self.dead_turns, key=lambda t: t.anchor["stream_position"]):
            if turn.started_after_submission:
                self.stats.after_submit += 1
                continue
            if submitted and turn.anchor["stream_position"] > submitted["stream_position"]:
                clamped.append(turn)
            else:
                failures[turn.anchor["stream_position"]].append(turn)
        entries = []
        for event in events[:end]:
            at = _clock(start, event["occurred_at"])
            if is_entry(event, self):
                entries += self.entries(event, at)
            entries += [
                self.dead_turn_entry(turn, at) for turn in failures[event["stream_position"]]
            ]
        if submitted is None:
            entries.append(self.missing("session_submitted event"))
        else:
            at = _clock(start, submitted["occurred_at"])
            entries += [self.dead_turn_entry(turn, at) for turn in clamped]
            source = (submitted["payload"] or {}).get("source")
            reason = SUBMIT_REASONS.get(source or "") or self.missing(f"submission source {source}")
            entries.append(f"**S** · {at} · {reason}")
        unplaced = [
            r
            for r in self.trace.revisions.values()
            if r["creation_reason"] not in SEED_REASONS
            and r["revision_id"] not in self.revision_ids
        ]
        cutoff = datetime.fromisoformat(submitted["occurred_at"]) if submitted else None
        for revision in sorted(unplaced, key=lambda r: r["created_at"]):
            if cutoff and datetime.fromisoformat(revision["created_at"]) > cutoff:
                self.stats.after_submit += 1
                continue
            self.stats.unplaced_revisions += 1
            entries.append(
                self.missing(f"trace event for revision {revision['revision_id']}")
                + "\n\n"
                + self.revision_entry(
                    revision["revision_id"],
                    _clock(start, revision["created_at"]),
                    f"Revision ({revision['creation_reason']})",
                )
            )
        header = "## Trace\n\n" + LEGEND + "\n\n"
        for prefix, label in (
            ("X", "AI turns that did not complete"),
            ("C", "Person stops followed by a later AI reply"),
        ):
            count = self.counters[prefix]
            if count:
                ids = ", ".join(f"{prefix}{i}" for i in range(1, count + 1))
                header += f"{label}: {count} ({ids}).\n\n"
        return header + "\n\n".join(entries)

    def final_section(self, submitted: dict[str, Any] | None) -> str:
        lines = ["## Final deliverables"]
        payload = (submitted or {}).get("payload") or {}
        if self.labels and "workspace_deliverables" not in payload:
            lines.append(self.missing("final deliverables in the submission event"))
            return "\n\n".join(lines)
        delivered = payload.get("workspace_deliverables") or []
        if not delivered and (submitted is None or not self.labels):
            lines.append(self.missing("final deliverables in the submission event"))
        for item in delivered:
            key = item["deliverable_key"]
            rid = self.revision_ids.get(item["revision_id"]) or self.missing(
                f"final revision {item['revision_id']} is not in the trace"
            )
            title = self.title(item["artifact_id"])
            lines.append(
                f"### {self.labels.get(key, key)}: {title}, final revision {rid} "
                f"`{item['revision_id']}`"
            )
            lines.append(self.revision_body(item["revision_id"], full=True))
        if submitted is not None:
            keys = {item["deliverable_key"] for item in delivered}
            for key, label in self.labels.items():
                if key not in keys:
                    self.stats.missing["deliverable_slot"] += 1
                    lines.extend([f"### {label}", "Not submitted."])
        return "\n\n".join(lines)

    def render(self, session_id: str, task: int, dimension_order: str, facts_sheet: str) -> str:
        events = self.trace.events
        started = next((e for e in events if e["event_type"] == "session_started"), None)
        submitted = next((e for e in events if e["event_type"] == "session_submitted"), None)
        header = {
            "Session": f"`{session_id}`",
            "Task": str(task),
            "Task brief": self.brief.get("title") or self.missing("brief title"),
            self.source_label: self.primary_source(self.sources())[0],
            "Dimension order": dimension_order,
            "Facts sheet": facts_sheet,
        }
        if self.trace.session is None:
            header["Session record"] = self.missing("session record")
        sections = [
            "| Field | Value |\n|---|---|\n"
            + "\n".join(f"| {key} | {value} |" for key, value in header.items()),
            self.brief_section(),
            self.starting_section(),
        ]
        if not events:
            sections.append("## Trace\n\n" + self.missing("event log"))
        else:
            if started is None:
                sections.append(
                    self.missing("session_started event; times count from the first event")
                )
            start = datetime.fromisoformat((started or events[0])["occurred_at"])
            sections.append(self.trace_section(start, submitted))
        sections.append(self.final_section(submitted))
        text = f"# Rater packet, Task {task}\n\n" + "\n\n".join(sections) + "\n"
        self.stats.words = len(text.split())
        return text
