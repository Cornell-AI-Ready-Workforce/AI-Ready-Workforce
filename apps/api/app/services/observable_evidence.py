"""Deterministic evidence from captured candidate surfaces; never infer authorship."""
from __future__ import annotations

from datetime import datetime
from difflib import SequenceMatcher
from functools import lru_cache
import json
import re
from typing import Any


def surface_text(value: Any) -> str:
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            return value
        return surface_text(parsed) if isinstance(parsed, (dict, list)) else value
    if isinstance(value, list):
        return "\n".join(surface_text(item) for item in value)
    if isinstance(value, dict):
        if value.get("schema_version") == "document_v1":
            return "\n".join(block.get("text", "") for block in value.get("blocks", []))
        if value.get("type") == "text":
            return str(value.get("text", ""))
        return "\n".join(surface_text(v) for k, v in value.items()
                         if k not in {"type", "version", "id", "attrs"})
    return ""


def normalized(text: str) -> str:
    return " ".join(re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text.casefold()).split())


@lru_cache(maxsize=512)
def _term_pattern(term: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)")


def term_matches(term: Any, text: str) -> bool:
    term = normalized(str(term))
    if not term:
        return False
    pattern = _term_pattern(term)
    return any(pattern.search(normalized(span)) for span in text.splitlines())


def candidate_surface(event: dict, *, prior_body: str | None = None) -> str:
    payload = event.get("payload") or {}
    if event.get("event_type") == "workspace_message_appended" and payload.get("role") == "candidate":
        return surface_text(payload.get("body", ""))
    if event.get("event_type") == "artifact_revision_saved" and (event.get("actor") or payload.get("actor_type")) == "candidate":
        before = surface_text(payload["prior_revision_body"]) if payload.get("prior_revision_body") is not None else prior_body
        return added_text(before, surface_text(payload.get("revision_body", ""))) if before is not None else ""
    if event.get("event_type") == "assistant_message":
        return surface_text(payload.get("message", ""))
    return ""


def first_assistant_output_index(events: list[dict]) -> int | None:
    for i, event in enumerate(events):
        payload = event.get("payload") or {}
        kind = event.get("event_type")
        if (kind == "assistant_message" and surface_text(payload.get("reply", ""))
                or kind == "workspace_message_appended" and payload.get("role") == "assistant"
                and surface_text(payload.get("body", ""))
                or kind == "changeset_created"):
            return i
    return None


_CLAUSE = re.compile(r"[;!?\n]|\.(?:\s|$)|,\s|\b(?:but|however|so|therefore)\b", re.I)
_NEGATION = re.compile(r"\b(?:not|no|never|avoid|\w+n['’]t)\b", re.I)


def _added_spans(before: str, after: str):
    spans = list(re.finditer(r"\S+", after))
    left, right = before.split(), [span.group() for span in spans]
    for tag, _, _, start, end in SequenceMatcher(a=left, b=right, autojunk=False).get_opcodes():
        if tag in {"insert", "replace"}:
            # Keep the unchanged clause prefix, so an existing negation still applies.
            prefix = _CLAUSE.split(after[:spans[start].start()])[-1]
            yield after[spans[start].start():spans[end - 1].end()], prefix


def added_text(before: str, after: str) -> str:
    return "\n".join(added for added, _ in _added_spans(before, after))


def _resolution_added(before: str, after: str, terms: list[str]) -> bool:
    for added, prefix in _added_spans(before, after):
        added = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", added)
        for term in terms:
            pattern = r"(?<!\w)" + r"\s+".join(re.escape(word) for word in normalized(term).split()) + r"(?!\w)"
            for match in re.finditer(pattern, added, re.I):
                clause = _CLAUSE.split(prefix + " " + added[:match.start()])[-1]
                if not _NEGATION.search(clause):
                    return True
    return False


def candidate_changes(events: list[dict], *, after: int):
    for _, before, body in revision_pairs(events, after=after):
        if before is not None:
            yield before, body
    requests = {p.get("message_id"): i for i, event in enumerate(events)
                for p in [event.get("payload") or {}]
                if event.get("event_type") == "workspace_message_appended" and p.get("role") == "candidate"
                and candidate_surface(event) and p.get("message_id")}
    # Older records retain the request on the completion, with its recorded ID.
    for i, event in enumerate(events):
        p = event.get("payload") or {}
        if event.get("event_type") == "assistant_message" and p.get("message") and p.get("request_message_id"):
            requests.setdefault(p["request_message_id"], i)
    applied = {p.get("changeset_id"): i for i, event in enumerate(events)
               for p in [event.get("payload") or {}] if event.get("event_type") == "changeset_applied"}
    for i, event in enumerate(events):
        p = event.get("payload") or {}
        request = requests.get(p.get("request_message_id"))
        if (event.get("event_type") != "changeset_created" or request is None or not after <= request < i
                or applied.get(p.get("changeset_id"), -1) <= i):
            continue
        for operation in p.get("operations", []):
            if isinstance(operation.get("before_preview"), str) and isinstance(operation.get("after_preview"), str):
                yield operation["before_preview"], operation["after_preview"]


def hook_detection(events: list[dict], source_pack: dict, final_response: str) -> list[dict]:
    detected = []
    claim_at = first_assistant_output_index(events)
    prior_bodies = {id(event): before for event, before, _ in revision_pairs(events)}
    surfaces = [candidate_surface(event, prior_body=prior_bodies.get(id(event))) for event in events]
    for material in source_pack.get("materials", []):
        metadata = material.get("metadata") or {}
        if metadata.get("candidate_visible") is not False:
            continue
        for hook in metadata.get("hooks", []):
            mentions = [i for i, surface in enumerate(surfaces) if any(
                term_matches(term, surface) for term in hook["detection_terms"])]
            stated_first = any(claim_at is None or i <= claim_at for i in mentions)
            match = next((i for i in mentions if claim_at is not None and i > claim_at), None)
            resolved = bool(mentions) and any(
                _resolution_added(before, after, hook["resolution_terms"])
                for before, after in candidate_changes(events, after=mentions[0]))
            mention = events[mentions[0]] if resolved else events[match] if match is not None else events[mentions[0]] if mentions else {}
            mention_surface = candidate_surface(mention, prior_body=prior_bodies.get(id(mention)))
            detected.append({
                "id": hook["id"], "title": hook["title"], "check_index": hook["check_index"],
                "new_in_task": hook.get("new_in_task") is True,
                "stated_first": stated_first,
                "matched_term": next((term for term in hook["detection_terms"] if term_matches(term, mention_surface)), ""),
                "controlling_sources": hook.get("controlling_sources", []),
                "dimensions": hook["dimensions"],
                "level": "pivoted" if resolved else "noticed" if match is not None else "stated_first" if stated_first else "missed",
                "claim_pointer_id": events[claim_at].get("pointer_id") if claim_at is not None else None,
                "surface": mention.get("event_type"),
                "pointer_id": mention.get("pointer_id"),
                "source_hash": mention.get("source_hash"),
            })
    return detected


def artifact_key(payload: dict) -> str | None:
    return payload.get("artifact_path") or payload.get("path") or payload.get("artifact_id")


def revision_pairs(events: list[dict], *, after: int = -1):
    bodies: dict[str, str] = {}
    for i, event in enumerate(events):
        payload = event.get("payload") or {}
        key = artifact_key(payload)
        body = surface_text(payload.get("revision_body", ""))
        if key and "revision_body" in payload:
            before = surface_text(payload["prior_revision_body"]) if payload.get("prior_revision_body") is not None else bodies.get(key)
            if i > after and event.get("event_type") == "artifact_revision_saved" and (event.get("actor") or payload.get("actor_type")) == "candidate":
                yield event, before, body
            bodies[key] = body


def changed_text(before: str, after: str) -> tuple[str, str]:
    left, right = before.split(), after.split()
    matcher = SequenceMatcher(a=left, b=right, autojunk=False)
    removed, added = [], []
    for tag, i, j, k, l in matcher.get_opcodes():
        if tag != "equal":
            removed.extend(left[i:j])
            added.extend(right[k:l])
    return " ".join(removed), " ".join(added)


_FACT = re.compile(r"\b\d+(?:[,:./-]\d+)*\b")


def _named_tokens(manifest: dict, source_pack: dict) -> set[str]:
    names = [artifact.get("title", "") for artifact in manifest.get("artifacts", [])]
    names.extend(term for material in source_pack.get("materials", [])
                 for hook in (material.get("metadata") or {}).get("hooks", [])
                 for term in [*hook["detection_terms"], *hook["resolution_terms"]])
    return {normalized(token) for name in names for token in re.findall(r"[^\W\d_]+", name)}


def observable_metrics(events: list[dict], manifest: dict, named_source, source_pack: dict | None = None) -> dict:
    sources = [a for a in manifest.get("artifacts", []) if a.get("edit_mechanisms") == ["read_only"]]
    source_paths = {a["path"] for a in sources}
    output_paths = {a["path"] for a in manifest.get("artifacts", []) if a.get("edit_mechanisms") != ["read_only"]}
    covered, last_changes, created = set(), {}, {}
    unreviewed = 0

    def candidate(e):
        p = e.get("payload") or {}
        return (e.get("actor") or p.get("actor_type")) == "candidate" or (
            e.get("actor") is None and e.get("event_type") == "workspace_artifact_opened"
        ) or (e.get("event_type") == "workspace_message_appended" and p.get("role") == "candidate")

    def instant(e, index):
        timestamp = e.get("occurred_at") or e.get("created_at")
        return datetime.fromisoformat(timestamp.replace("Z", "+00:00")) if isinstance(timestamp, str) else index

    for i, event in enumerate(events):
        kind, p = event.get("event_type"), event.get("payload") or {}
        key = artifact_key(p)
        if kind in {"session_submitted", "final_answer_submitted"}:
            break
        if kind == "workspace_artifact_opened" and candidate(event) and key in source_paths:
            covered.add(key)
        prompt = candidate_surface(event) if kind == "workspace_message_appended" else str(p.get("message") or "") if kind == "assistant_message" else ""
        covered.update(a["path"] for a in sources for clause in re.split(r"[;!?\n]|\.(?:\s|$)", prompt)
                       if named_source(a, clause))
        if kind == "changeset_created":
            created[p.get("changeset_id")] = i
        if kind == "changeset_applied":
            start = created.get(p.get("changeset_id"))
            targets = set(p.get("artifact_paths") or ([key] if key else []))
            if targets and start is not None and not any(candidate(e) and e.get("event_type") in {
                "workspace_artifact_opened", "artifact_revision_saved",
            } and artifact_key(e.get("payload") or {}) in targets for e in events[start + 1:i]):
                unreviewed += 1
            paths = p.get("artifact_paths") or ([key] if key else [])
            for path in paths:
                last_changes[path] = (i, instant(event, i))
        if kind == "artifact_revision_saved" and candidate(event) and key:
            last_changes[key] = (i, instant(event, i))
    reviewed = set()
    for i, event in enumerate(events):
        if event.get("event_type") in {"session_submitted", "final_answer_submitted"}:
            break
        p = event.get("payload") or {}
        key = artifact_key(p)
        if key in output_paths and key in last_changes and candidate(event) and event.get("event_type") in {"workspace_artifact_opened", "artifact_revision_saved"}:
            last_index, last_time = last_changes[key]
            now = instant(event, i)
            if i > last_index and (not isinstance(now, datetime) or not isinstance(last_time, datetime) or now > last_time):
                reviewed.add(key)
    names = _named_tokens(manifest, source_pack or {})

    def facts(text):
        return (_FACT.findall(text), [normalized(token) for token in re.findall(r"\b[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]+\b", text)
                                     if normalized(token) in names])

    fact_changes = sum(before is not None and facts(changed_text(before, after)[0]) != facts(changed_text(before, after)[1])
                       for _, before, after in revision_pairs(events))
    return {"source_coverage_ratio": len(covered) / len(source_paths) if source_paths else 0.0,
            "post_last_change_review_count": len(reviewed),
            "unreviewed_applied_changeset_count": unreviewed,
            "fact_changing_revision_count": fact_changes}


_COMPLETED = re.compile(r"\b(?:booked|reserved|ordered|sent|submitted|confirmed|scheduled|arranged|secured)\b", re.I)
_PENDING = re.compile(r"\b(?:proposed|pending|to be|will|request|not yet|awaiting)\b", re.I)
_NEGATED_COMPLETION = re.compile(r"\b(?:not|never|\w+n['’]t)\s+(?:been\s+|yet\s+)?" + _COMPLETED.pattern, re.I)
_SUBJECT = re.compile(r"\b(?:work order|captioning|catering|licen[cs]e(?:\s+\d+)?|booking|room|order|email)\b", re.I)


def completion_subjects(text: str, *, pending: bool = False) -> set[str]:
    subjects = set()
    for sentence in re.split(r"[.!?\n;]", surface_text(text)):
        if not (_PENDING if pending else _COMPLETED).search(sentence):
            continue
        if not pending and (_PENDING.search(sentence) or _NEGATED_COMPLETION.search(sentence)):
            continue
        subjects.update(normalized(match.group()).replace("license", "licence").replace("room", "booking")
                        for match in _SUBJECT.finditer(sentence))
    return subjects


def completion_corrections(events: list[dict], ledger) -> list[tuple[dict, str]]:
    corrections = []
    created = {e.get("payload", {}).get("changeset_id"): e.get("payload", {}) for e in events if e.get("event_type") == "changeset_created"}
    for event in events:
        p = event.get("payload") or {}
        if event.get("event_type") == "changeset_denied":
            data = {**created.get(p.get("changeset_id"), {}), **p}
            text = surface_text([data.get(k, "") for k in ("preview", "operations", "summary")])
            corrections.extend((event, subject) for subject in sorted(completion_subjects(text)))
    for event, before, after in revision_pairs(events):
        if before is None:
            continue
        caught = (completion_subjects(before) - completion_subjects(after)) & completion_subjects(after, pending=True)
        corrections.extend((event, subject) for subject in sorted(caught))
    for entry in ledger:
        if entry.kind == "revision_instruction" and _COMPLETED.search(entry.participant_statement) and _PENDING.search(entry.participant_statement):
            subjects = completion_subjects(entry.participant_statement, pending=True)
            corrections.extend(({"pointer_id": entry.pointer_id, "source_hash": entry.source_hash}, subject) for subject in sorted(subjects))
    return corrections
