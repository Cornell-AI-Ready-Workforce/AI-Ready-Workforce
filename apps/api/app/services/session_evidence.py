"""Session evidence helpers that the steps_v1 scorer, its feedback chat and pack validation share.

They cover document and evidence text, row time order, the bounded evidence projection and the
price catalog quote check.
"""

import json
import re
from collections import Counter
from datetime import datetime
from difflib import SequenceMatcher

from app.content.formats import resolve_format
from app.core.output_html import parse_output


def document_text(content, *, metadata=None):
    return resolve_format(None, {'content': content, 'metadata': metadata}).document_text(content)


def feedback_field_limits(revision: dict) -> dict:
    """Match decorateMail in cowork/profiles/email.ts on the stored output header.

    Markdown alone cannot distinguish an email's locked From from a body line.
    The editor uses the display name and leaves other senders editable.
    """
    if revision["content"] is None or resolve_format(None, revision).format_id != "output_html_v1":
        return {}
    root = parse_output(revision["content"], size_guard=False)
    if root.get("data-profile") != "email":
        return {}
    sender = root.find("body/main/header/p[@data-field='from']")
    value = " ".join("".join(sender.itertext()).split())
    parts = re.fullmatch(r"(.*?) ?<([^<>]*)>", value)
    name = (parts[1] or parts[2]) if parts else value
    return {"system_set_fields": ["from"]} if name == "[You]" else {}


def _time(row):
    value = row.get('occurred_at') or row.get('created_at')
    if not value:
        raise ValueError('moves_evidence_order_missing')
    parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('moves_evidence_order_ambiguous')
    return parsed


# The bounded evidence projection sends complete text up to this size; scoring.py bounds a truncated event trace.
EVIDENCE_BYTE_LIMIT = 512_000


def evidence_text(value, *, metadata=None) -> str:
    """Expose document string values as text, never a Python dict repr."""
    return resolve_format(None, {"content": value, "metadata": metadata}).feedback_evidence_text(value)


# Keep semantic links and timing; transport ids, hashes, and producer metadata
# are not evidence. Unlike the legacy trace, this projection never slices text.
_EVENT_LINKS = {"actor_type", "message_id", "request_message_id", "assistant_message_id", "role", "seq",
                "artifact_id", "artifact_revision_id", "revision_id", "parent_revision_id", "artifact_path",
                "artifact_paths", "path", "source", "status", "changeset_id", "active_changeset_id",
                "supersedes_changeset_id", "operation_count", "tool_name", "tool", "outcome_kind"}
_EVENT_TEXT = {
    "workspace_message_appended": {"body", "body_truncated"},
    "assistant_message": {"message", "reply", "reply_truncated"},
    "artifact_revision_saved": {"revision_body", "prior_revision_body"},
    "workspace_artifact_opened": {"artifact_type", "title"},
    "session_submitted": {"primary_deliverable_id"},
    "changeset_created": set(), "changeset_allowed": set(), "changeset_applied": set(),
    "changeset_denied": set(), "changeset_staled": set(), "changeset_superseded": set(),
    "changeset_apply_failed": set(), "changeset_chat_opened": set(),
    "assistant_turn_started": set(), "assistant_turn_completed": set(),
    "verification_step_completed": set(),
}


def _new_sentences(line, block, removed_lines, removed_text):
    """The sentences of a changed line that neither a removed line nor the closest line of its replaced block holds."""
    old_text = None
    kept = []
    pieces = re.split(r"(?<=[.!?])(\s+)", line)
    for sentence, gap in zip(pieces[::2], pieces[1::2] + [""]):
        if not sentence.strip() or sentence in removed_text:
            continue
        # Finding the closest line compares characters for each line pair, so do it only when a block line has the sentence.
        if any(sentence in old + "\n" for old in block):
            if old_text is None:
                matcher = SequenceMatcher(None, "", line.rstrip('\r\n'))

                def ratio(old):
                    matcher.set_seq1(old)
                    return matcher.ratio()

                old_text = "\n".join([max(block, key=ratio), *removed_lines])
            if sentence in old_text:
                continue
        kept.append(sentence + gap)
    return "".join(kept)


def bounded_evidence(messages, events, revisions, change_sets, *, task_prompt, final_response, items):
    from app.services.scoring import ScoringEvidenceOverflow, _blind_task_events

    def byte_size(value):
        return len(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))

    def keep(row, fields):
        return {key: value for key, value in row.items() if key in fields}

    def require_size(section, value):
        size = byte_size(value)
        if size > budget:
            raise ScoringEvidenceOverflow(kept=0, dropped=1, section=section, size_bytes=size, limit_bytes=budget)

    budget = EVIDENCE_BYTE_LIMIT
    messages = [keep(message, {"message_id", "role", "body", "seq", "created_by_actor", "created_at",
                              "attached_quotes", "open_file"})
                for message in messages]
    projected_revisions = []
    source_revisions = {row.get("revision_id"): row for row in revisions}
    revision_texts = {row.get("revision_id"): evidence_text(row.get("content"), metadata=row.get("metadata")) for row in revisions}
    seen_text = {}
    for revision in revisions:
        row = keep(revision, {"revision_id", "artifact_id", "parent_revision_id", "revision_number",
                              "created_by_actor", "created_at", "created_from_changeset_id", "content_hash", "creation_reason"})
        row.update(keep(revision.get("metadata") or {}, {"path", "title", "artifact_type"}))
        content = evidence_text(revision.get("content"), metadata=revision.get("metadata"))
        if revision.get("creation_reason") == "candidate_restore":
            row["added_lines"] = ""
        elif revision.get("created_by_actor") == "candidate":
            parent_id = revision.get("parent_revision_id")
            if parent_id is None:
                row["added_lines"] = content
            else:
                parent = source_revisions.get(parent_id)
                if parent is None or parent.get("artifact_id") != revision.get("artifact_id"):
                    raise ValueError("moves_revision_parent_missing")
                before, after = revision_texts[parent_id].splitlines(), content.splitlines()
                original_lines = content.splitlines(keepends=True)
                added = []
                # Blank lines are junk: as match anchors they make the diff quadratic.
                opcodes = SequenceMatcher(lambda line: not line.strip(), before, after, autojunk=False).get_opcodes()
                removed = Counter(line for tag, i, j, _, _ in opcodes if tag != "equal" for line in before[i:j])
                pending = []
                for tag, old_start, old_end, start, end in opcodes:
                    if tag in {"insert", "replace"}:
                        # An edit inside an inherited line does not make its untouched sentences the person's.
                        for offset, line in enumerate(original_lines[start:end]):
                            key = line.rstrip('\r\n')
                            if removed[key]:
                                removed[key] -= 1
                                continue
                            block = before[old_start:old_end] if tag == "replace" else []
                            if (old_end - old_start) * (end - start) > 10_000:
                                block = block[offset:offset + 1]
                            pending.append((line, block))
                removed_lines = list(removed.elements())
                removed_text = "\n".join(removed_lines)
                for line, block in pending:
                    kept = _new_sentences(line, block, removed_lines, removed_text)
                    if kept:
                        added.append(kept if kept.endswith("\n") or not line.endswith("\n") else kept.rstrip() + "\n")
                row["added_lines"] = "".join(added) if any(line.strip() for line in added) else ""
        if content in seen_text:
            row["content_ref"] = seen_text[content]
        else:
            row["content"] = content
            if row.get("revision_id"):
                seen_text[content] = row["revision_id"]
        projected_revisions.append(row)
    revisions = projected_revisions
    compact_changes = []
    for change_set in change_sets:
        row = keep(change_set, {"changeset_id", "status", "summary", "created_by_actor", "decided_by_actor",
                                "created_at", "decided_at", "applied_at", "supersedes_changeset_id"})
        row["operations"] = []
        for operation in change_set.get("operations", []):
            compact = keep(operation, {"operation_type", "target_artifact_id", "target_artifact_type",
                                       "base_revision_id", "summary"})
            payload = operation.get("operation_payload") or {}
            compact.update(keep(payload.get("metadata") or {}, {"path"}))
            compact["content_bytes"] = byte_size(payload.get("content"))
            row["operations"].append(compact)
        compact_changes.append(row)
    change_sets = compact_changes
    message_bodies = {message.get("message_id"): message.get("body") for message in messages}
    assistant_bodies = [message["body"] for message in messages
                        if message.get("role") == "assistant" and isinstance(message.get("body"), str)]
    candidate_bodies = [message["body"] for message in messages
                        if message.get("role") == "candidate" and isinstance(message.get("body"), str)]
    revision_ids = {revision.get("revision_id") for revision in revisions}
    clean_events = []
    for event in _blind_task_events(events):
        if event.get("event_type") == "workspace_artifact_opened" and (event.get("payload") or {}).get("trigger") == "assistant_update":
            continue
        kind = event.get("event_type", "")
        if kind not in _EVENT_TEXT:
            continue
        raw_payload = event.get("payload") or {}
        payload = keep(raw_payload, _EVENT_LINKS | _EVENT_TEXT[kind])
        for text_key, id_key in (("body", "message_id"), ("message", "request_message_id")):
            if payload.get(id_key) in message_bodies and payload.get(text_key) == message_bodies[payload[id_key]]:
                payload.pop(text_key, None)
        if kind == "assistant_message":
            if payload.get("message") in candidate_bodies:
                payload.pop("message", None)
            reply = payload.get("reply")
            if isinstance(reply, str) and any(
                body.startswith(reply) if payload.get("reply_truncated") else body == reply for body in assistant_bodies
            ):
                payload.pop("reply", None)
        if payload.get("revision_id") in revision_ids and payload.get("revision_id") is not None:
            payload.pop("revision_body", None)
            payload.pop("prior_revision_body", None)
        clean_events.append({**keep(event, {"event_type", "actor", "stream_position"}),
                             **({"occurred_at": event.get("occurred_at") or event["created_at"]}
                                if event.get("occurred_at") or event.get("created_at") else {}), "payload": payload})
    events = clean_events
    sections = dict(messages=messages, events=events, revisions=revisions, change_sets=change_sets)
    for name, section in sorted(sections.items(), key=lambda item: byte_size(item[1]), reverse=True):
        require_size(name, section)
    require_size("total", dict(**sections, task_prompt=task_prompt, final_response=final_response, items=items))
    return messages, events, revisions, change_sets


def catalog_quote_miss(materials) -> str | None:
    """The first price catalog service whose quote its cited source's frozen text does not hold.
    Publication, activation and pack validation refuse it; session launch does not, so a published
    family keeps launching as before. A catalog whose `services` is absent or not a mapping raises
    ValueError(`price_catalog_services_invalid`)."""
    from app.content.formats.plain import evidence_text_mode

    sources = {material.id: material for material in materials if material.metadata.get("candidate_visible") is True}
    for material in materials:
        catalog = material.metadata.get("price_catalog")
        if not isinstance(catalog, dict):
            continue
        services = catalog.get("services")
        if not isinstance(services, dict):
            raise ValueError("price_catalog_services_invalid")
        for name, row in services.items():
            source_id = row.get("source_id") if isinstance(row, dict) else None
            source = sources.get(source_id) if isinstance(source_id, str) else None
            with evidence_text_mode(frozen=True):
                text = document_text(source.content, metadata=source.metadata) if source is not None else ""
            quote = row.get("source_quote") if source is not None else None
            if not isinstance(quote, str) or quote not in text:
                return str(name)
    return None
