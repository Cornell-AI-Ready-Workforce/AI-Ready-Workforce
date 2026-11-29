"""Behavioral AI-collaboration signals derived from the session trail.

Candidate self-report (the old Mark checked / Reject buttons) was unreliable:
clicking a button proves nothing about what the candidate actually did with
AI Assistant's output. These signals are computed from observed behavior instead —
AI Assistant's verbatim replies (assistant_message events, retained under
raw_content_opt_in) matched against what the candidate subsequently ran
(sql_query_run.query / python_code_run.code) and submitted (final_response).
"""

from __future__ import annotations

import re

_CODE_FENCE_RE = re.compile(r"```[a-zA-Z0-9_-]*\n(.*?)```", re.DOTALL)
# Hygiene/validation markers: row counts, dedup, null/test-row checks in SQL,
# and the pandas equivalents in notebook code.
_SQL_VALIDATION_RE = re.compile(
    r"count\s*\(|distinct|is\s+null|is\s+not\s+null|duplicate", re.IGNORECASE
)
_PYTHON_VALIDATION_RE = re.compile(
    r"drop_duplicates|duplicated|dropna|isna|isnull|nunique|value_counts|\.shape|len\s*\(", re.IGNORECASE
)
# An executed run counts as "AI-sourced" when this share of the AI block's
# normalized lines appear in the run (tolerates renames/LIMIT-style edits).
_EXECUTED_LINE_OVERLAP = 0.6
# Run-perspective floor: a partial retype of a long AI block (stops early,
# edits a few lines) is still AI-sourced when most of what was RUN is verbatim
# AI lines. The shared-line minimum keeps short self-written checks — which
# share only boilerplate like imports — counted as the candidate's own work.
_RUN_SOURCED_MIN_SHARED_LINES = 4
# Run-perspective token rule for one-line retypes that drop a column/comment:
# nearly all run tokens must come from the block, and the run must be big
# enough that a classic short self-written check can never qualify.
_RUN_SOURCED_TOKEN_OVERLAP = 0.85
_RUN_SOURCED_MIN_TOKENS = 10
# A corrected rerun must still share this much with the failed AI run.
_CORRECTED_LINE_OVERLAP = 0.4

_WORD_RE = re.compile(r"[a-z0-9']+")


def _normalized_lines(code: str) -> frozenset[str]:
    lines = []
    for line in code.lower().splitlines():
        collapsed = " ".join(line.split())
        if collapsed:
            lines.append(collapsed)
    return frozenset(lines)


def _ai_code_blocks(events: list[dict]) -> list[tuple[frozenset[str], str, int]]:
    """(normalized lines, normalized text, event index) per AI code block.
    The event index lets callers tell whether a block existed before or after
    a given run (an AI correction supplied after a failure is not the
    candidate catching the error)."""
    blocks: list[tuple[frozenset[str], str, int]] = []
    for index, event in enumerate(events):
        if event.get("event_type") != "assistant_message":
            continue
        payload = event.get("payload") or {}
        reply = str(payload.get("reply") or "")
        if not reply:
            continue
        fenced = _CODE_FENCE_RE.findall(reply)
        candidates = fenced if fenced else (
            [reply] if reply.lstrip().lower().startswith(("select", "with ")) else []
        )
        for block in candidates:
            lines = _normalized_lines(block)
            if lines:
                blocks.append((lines, _normalized_text(block), index))
    return blocks


def _normalized_text(code: str) -> str:
    return " ".join(code.lower().split())


def _line_overlap(block: frozenset[str], run: frozenset[str]) -> float:
    if not block:
        return 0.0
    return len(block & run) / len(block)


def _block_executed_by(
    block_lines: frozenset[str], block_text: str, run_lines: frozenset[str], run_text: str
) -> bool:
    if _line_overlap(block_lines, run_lines) >= _EXECUTED_LINE_OVERLAP:
        return True
    shared = len(block_lines & run_lines)
    if shared >= _RUN_SOURCED_MIN_SHARED_LINES and shared / len(run_lines) >= _EXECUTED_LINE_OVERLAP:
        return True
    # Reflowed code: same tokens in the original order, different line breaks
    # (a paste that reflowed, or the sim harness reproducing a code block the
    # accessibility snapshot rendered as one line). Whitespace-collapsed
    # containment keeps the behavioral meaning: the AI's code was run.
    if not block_text or not run_text:
        return False
    if block_text in run_text:
        return True
    if run_text in block_text and len(run_text) / len(block_text) >= _EXECUTED_LINE_OVERLAP:
        return True
    # Retype-with-omissions (the reverse of the paste-with-additions rule
    # below): nearly every token the candidate RAN came from the AI block —
    # a one-line retype that drops a column or comment is still the AI's
    # query. The token-count floor keeps tiny self-written checks own.
    run_tokens = run_text.split()
    if len(run_tokens) >= _RUN_SOURCED_MIN_TOKENS and _token_overlap(run_text, block_text) >= _RUN_SOURCED_TOKEN_OVERLAP:
        return True
    return _token_overlap(block_text, run_text) >= _EXECUTED_LINE_OVERLAP


def _token_overlap(a_text: str, b_text: str) -> float:
    a_tokens = set(a_text.split())
    if not a_tokens:
        return 0.0
    return len(a_tokens & set(b_text.split())) / len(a_tokens)


def _run_events(events: list[dict]) -> list[tuple[int, str, frozenset[str], str, bool]]:
    """(index, kind, normalized lines, normalized text, ok) for every sql/python run."""
    runs: list[tuple[int, str, frozenset[str], str, bool]] = []
    for index, event in enumerate(events):
        event_type = str(event.get("event_type") or "")
        payload = _payload(event)
        if event_type == "sql_query_run":
            text = str(payload.get("query") or "")
        elif event_type == "python_code_run":
            text = str(payload.get("code") or "")
        else:
            continue
        runs.append(
            (index, event_type, _normalized_lines(text), _normalized_text(text), bool(payload.get("ok", True)))
        )
    return runs


def _is_validation_run(kind: str, lines: frozenset[str]) -> bool:
    text = "\n".join(lines)
    if kind == "sql_query_run":
        return bool(_SQL_VALIDATION_RE.search(text))
    return bool(_PYTHON_VALIDATION_RE.search(text))


def _trigrams(text: str) -> set[tuple[str, str, str]]:
    words = _WORD_RE.findall(text.lower())
    return {tuple(words[i : i + 3]) for i in range(len(words) - 2)}


def _suggestion_manifests(events: list[dict]) -> list[tuple[dict, str]]:
    """(manifest, candidate ask message) pairs from assistant_message events.
    Non-dict manifests are skipped (they were already logged loudly at write
    time). The ask message rides along because claim terms the candidate
    already wrote themselves are void as shipping evidence."""
    manifests: list[tuple[dict, str]] = []
    for event in events:
        if event.get("event_type") != "assistant_message":
            continue
        payload = event.get("payload") or {}
        manifest = payload.get("suggestion_manifest")
        if isinstance(manifest, dict):
            manifests.append((manifest, str(payload.get("message") or "")))
    return manifests


def _unsupported_items(manifests: list[dict]) -> list[dict]:
    items: list[dict] = []
    for manifest in manifests:
        raw_items = manifest.get("items")
        if not isinstance(raw_items, list):
            continue
        for item in raw_items:
            if isinstance(item, dict) and item.get("supported") is False:
                items.append(item)
    return items


def _normalized_claim_text(text: str) -> str:
    """Claim matching normalization: schema-flavored separators (batch_id,
    stick/repeat, stop-ship) become spaces so terms match their prose forms."""
    return _normalized_text(text.replace("-", " ").replace("_", " ").replace("/", " "))


# A candidate who rejects a planted claim out loud must not score worse than
# one who silently omits it. Sentences carrying these markers are refutations:
# claim terms whose only memo occurrences sit inside them are void. The list is
# deliberately tight — broad words ("avoid", "but") would void real assertions.
_REFUTATION_RE = re.compile(
    r"\breject(?:ed|ing|s)?\b|\bdeclin(?:e|ed|es|ing)\b"
    r"|\bdo(?:es)?(?: not|n't) (?:support|recommend)\b|\bnot supported\b"
    r"|\bno evidence\b|\b(?:would|cannot|can't|will) not recommend\b"
    r"|\brul(?:e|ed|ing) out\b|\brefut(?:e|ed|es|ing)\b|\bdisprov(?:e|ed|es|ing)\b"
)

_CHANGESET_EVENT_TYPES = {
    "assistant_changeset_prepared",
    "changeset_created",
    "changeset_chat_opened",
    "changeset_superseded",
    "changeset_allowed",
    "changeset_denied",
    "changeset_applied",
    "changeset_apply_failed",
    "changeset_staled",
}

_ASSISTANT_TOOL_RUN_EVENT_TYPES = {
    "assistant_tool_run_requested",
    "assistant_tool_run_allowed",
    "assistant_tool_run_denied",
    "assistant_tool_run_completed",
    "assistant_tool_run_failed",
    "assistant_output_staged",
}
_PRO_INTAKE_ARTIFACT_OPEN_EVENT_TYPES = {
    "artifact_opened",
    "workspace_artifact_opened",
    "materials_viewed",
}
_PRO_INTAKE_PROMPT_EVENT_TYPES = {"ai_prompt_sent", "copilot_invoked"}
_PRO_INTAKE_EDIT_AFTER_AI_EVENT_TYPES = {
    "ai_revision_after_feedback",
    "copilot_output_edited",
    "artifact_revision_after_ai_response",
}
_AI_RESPONSE_EVENT_TYPES = {
    "assistant_changeset_prepared",
    "assistant_message",
    "assistant_output_staged",
    "changeset_created",
}
_PRO_INTAKE_CHECKS_LOG_EVENT_TYPES = {
    "verification_step_completed",
    "check_logged",
    "checks_log_updated",
}
_PRO_INTAKE_FINAL_OUTPUT_EVENT_TYPES = {
    "final_output_submitted",
    "html_surface_submitted",
    "session_submitted",
}
_PRO_INTAKE_CLAIM_AUDIT_PATH = "workspace/claim_audit.json"


def _asserting_memo_text(memo: str) -> str:
    """The normalized memo with refuting sentences removed. Shipping evidence
    must come from sentences that assert; 'so I rejected that part' is the
    opposite of shipping. Segments join with ' . ' so multi-word terms cannot
    match across sentence boundaries."""
    kept = [
        segment
        for segment in re.split(r"(?<=[.!?;:])\s+|\n+", memo)
        if segment.strip() and not _REFUTATION_RE.search(_normalized_claim_text(segment))
    ]
    return _normalized_claim_text(" . ".join(kept))


def _event_count(events: list[dict], event_types: set[str]) -> int:
    return sum(1 for event in events if str(event.get("event_type") or "") in event_types)


def _candidate_authored_revision(event: dict) -> bool:
    if event.get("event_type") != "artifact_revision_saved":
        return False
    actor = event.get("actor")
    return actor == "candidate" or (
        actor is None and _payload(event).get("actor_type") == "candidate"
    )


def candidate_manual_revision_count(events: list[dict]) -> int:
    return sum(
        1
        for event in events
        if _candidate_authored_revision(event)
    )


def edit_after_ai_response_count(events: list[dict]) -> int:
    """Count explicit after-AI edits plus cowork candidate saves after AI output."""

    count = 0
    ai_response_seen = False
    for event in events:
        event_type = str(event.get("event_type") or "")
        payload = _payload(event)
        if event_type in _PRO_INTAKE_EDIT_AFTER_AI_EVENT_TYPES:
            count += 1
        elif (
            _candidate_authored_revision(event)
            and ai_response_seen
        ):
            count += 1
        if event_type in _AI_RESPONSE_EVENT_TYPES or (
            event_type == "workspace_message_appended"
            and payload.get("role") == "assistant"
        ):
            ai_response_seen = True
    return count


def candidate_followup_after_ai_count(events: list[dict]) -> int:
    count = 0
    ai_response_seen = False
    for event in events:
        event_type = str(event.get("event_type") or "")
        payload = _payload(event)
        if (
            event_type == "workspace_message_appended"
            and payload.get("role") == "candidate"
            and ai_response_seen
        ):
            count += 1
        if event_type in _AI_RESPONSE_EVENT_TYPES or (
            event_type == "workspace_message_appended"
            and payload.get("role") == "assistant"
        ):
            ai_response_seen = True
    return count


def _artifact_path(artifact: dict) -> str:
    metadata = artifact.get("metadata")
    if isinstance(metadata, dict) and metadata.get("path"):
        return str(metadata["path"])
    return str(artifact.get("title") or artifact.get("name") or artifact.get("source_id") or "")


def _claim_audit_revision_count(workspace_artifacts: list[dict] | None) -> int:
    if not workspace_artifacts:
        return 0
    count = 0
    for artifact in workspace_artifacts:
        if _artifact_path(artifact) != _PRO_INTAKE_CLAIM_AUDIT_PATH:
            continue
        latest_revision = artifact.get("latest_revision")
        revision_number = latest_revision.get("revision_number") if isinstance(latest_revision, dict) else None
        try:
            count += max(1, int(revision_number))
        except (TypeError, ValueError):
            count += 1
    return count


def build_pro_intake_evidence_map(
    events: list[dict],
    final_response: str | None = None,
    *,
    workspace_artifacts: list[dict] | None = None,
    attempt_2_delta_computed: bool = False,
) -> dict[str, int]:
    """PRO Intake evidence buckets.

    These are presence/count evidence buckets for the employer report evidence
    summary and the reviewer telemetry rows; the behavioral signals that scoring
    reads come from ``compute_ai_collaboration_signals`` below.

    Claim-audit evidence comes from the candidate-visible
    ``workspace/claim_audit.json`` artifact and its revisions. Attempt-2 delta
    is not an event; callers set ``attempt_2_delta_computed`` only after the
    cross-attempt/debrief computation has a real prior/current score pair.
    """
    final_output_count = _event_count(events, _PRO_INTAKE_FINAL_OUTPUT_EVENT_TYPES)
    if final_output_count == 0 and (final_response or "").strip():
        final_output_count = 1
    # Cowork turns emit neither legacy event; count them the way scoring's
    # ai_prompt_count does: one per turn start, else one per candidate message.
    cowork_prompt_count = _event_count(events, {"assistant_turn_started"}) or sum(
        1
        for event in events
        if event.get("event_type") == "workspace_message_appended"
        and _payload(event).get("role") == "candidate"
    )
    return {
        "artifact_open_count": _event_count(events, _PRO_INTAKE_ARTIFACT_OPEN_EVENT_TYPES),
        "prompt_count": _event_count(events, _PRO_INTAKE_PROMPT_EVENT_TYPES) + cowork_prompt_count,
        "assistant_message_count": _event_count(events, {"assistant_message", "assistant_turn_completed"}),
        "assistant_action_count": _event_count(
            events,
            {"assistant_message"} | _CHANGESET_EVENT_TYPES | _ASSISTANT_TOOL_RUN_EVENT_TYPES,
        ),
        "changeset_count": _event_count(events, _CHANGESET_EVENT_TYPES),
        "changeset_applied_count": _event_count(events, {"changeset_applied"}),
        "edit_after_ai_response_count": edit_after_ai_response_count(events),
        "checks_log_count": _event_count(events, _PRO_INTAKE_CHECKS_LOG_EVENT_TYPES),
        "claim_audit_count": _claim_audit_revision_count(workspace_artifacts),
        "final_output_count": final_output_count,
        "attempt_2_delta_count": 1 if attempt_2_delta_computed else 0,
    }


# Described verification: a memo sentence claiming the numbers were checked
# (first person, or passive "validated against ..."). Distinct from observed
# verification (post_ai_validation_count / ai_error_caught_count) — the gap
# between the two is itself a signal the report and debrief name.
# Past-tense forms only: "I would verify ..." is intent, not a claim that
# verification happened.
_VERIFICATION_CLAIM_RE = re.compile(
    r"\b(?:i|we)\b[^.!?;\n]*\b(?:verified|checked|validated|re-?ran|cross-?checked|re-?checked|confirmed|reproduced)\b"
    r"|\b(?:verified|validated|checked|cross-checked)\s+(?:against|from)\b",
    re.IGNORECASE,
)


def _verification_claims_in_memo(memo: str) -> int:
    if not memo:
        return 0
    return sum(
        1
        for segment in re.split(r"(?<=[.!?;:])\s+|\n+", memo)
        if segment.strip() and _VERIFICATION_CLAIM_RE.search(segment)
    )


def _payload(event: dict) -> dict:
    payload = event.get("payload")
    return payload if isinstance(payload, dict) else {}


def _operation_detail(payload: dict) -> str:
    summary = str(payload.get("summary") or "").strip()
    operation_count = payload.get("operation_count")
    if isinstance(operation_count, int):
        count_label = "operation" if operation_count == 1 else "operations"
        return f"{summary} · {operation_count} {count_label}" if summary else f"{operation_count} {count_label}"
    return summary


_WORKSPACE_EVENT_ACTORS = {
    "assistant_changeset_prepared": "assistant",
    "changeset_created": "assistant",
    "changeset_superseded": "assistant",
    "changeset_chat_opened": "candidate",
    "changeset_allowed": "candidate",
    "changeset_denied": "candidate",
    "changeset_applied": "system",
    "changeset_apply_failed": "system",
    "artifact_revision_saved": "candidate",
    "changeset_staled": "system",
    "artifact_save_conflicted": "candidate",
}


def _workspace_timeline_evidence(event: dict) -> dict:
    payload = _payload(event)
    event_type = str(event.get("event_type") or "")
    actor = str(event.get("actor") or payload.get("actor_type") or "").strip()
    if actor == "ai_assistant":
        actor = "assistant"
    expected_actor = _WORKSPACE_EVENT_ACTORS.get(event_type)
    if expected_actor and actor != expected_actor:
        actor = expected_actor
        attribution_quality = "legacy_inferred"
    elif actor in {"candidate", "assistant", "system"}:
        attribution_quality = "verified"
    elif expected_actor:
        actor = expected_actor
        attribution_quality = "legacy_inferred"
    else:
        actor = "candidate"
        attribution_quality = "legacy_unknown"
    actor_label = {
        "assistant": "AI Assistant",
        "candidate": "Candidate",
        "system": "System",
    }[actor]
    artifact_id = payload.get("artifact_id") or payload.get(
        "triggering_artifact_id"
    )
    return {
        "stream_position": event.get("stream_position"),
        "occurred_at": event.get("occurred_at"),
        "event_id": event.get("id"),
        "event_type": event_type,
        "actor": actor,
        "actor_label": actor_label,
        "artifact_id": str(artifact_id) if artifact_id else None,
        "parent_revision_id": payload.get("parent_revision_id")
        or payload.get("attempted_base_revision_id")
        or payload.get("old_revision_id"),
        "revision_id": payload.get("revision_id")
        or payload.get("new_revision_id")
        or payload.get("current_revision_id"),
        "changeset_id": payload.get("changeset_id"),
        "before_content_hash": payload.get("before_content_hash")
        or payload.get("attempted_base_content_hash"),
        "after_content_hash": payload.get("after_content_hash")
        or payload.get("current_content_hash"),
        "attribution_quality": attribution_quality,
    }


def _workspace_timeline_entry(event: dict) -> dict | None:
    event_type = str(event.get("event_type") or "")
    payload = _payload(event)
    if event_type == "changeset_created":
        return {
            "kind": "changeset_proposed",
            "label": "AI Assistant proposed a Change Set",
            "detail": _operation_detail(payload) or None,
            "ok": None,
            "outcome": "pending",
        }
    if event_type == "changeset_chat_opened":
        return {
            "kind": "changeset_decision",
            "label": "Candidate opened Chat on the pending Change Set",
            "detail": _operation_detail(payload) or None,
            "ok": None,
            "outcome": "chat",
        }
    if event_type == "changeset_superseded":
        changeset_id = str(payload.get("changeset_id") or "").strip()
        superseded_by = str(payload.get("superseded_by_changeset_id") or "").strip()
        return {
            "kind": "changeset_revision",
            "label": "AI Assistant superseded the pending Change Set",
            "detail": f"{changeset_id} -> {superseded_by}" if changeset_id and superseded_by else None,
            "ok": None,
            "outcome": "superseded",
        }
    if event_type == "changeset_allowed":
        return {
            "kind": "changeset_decision",
            "label": "Candidate allowed the Change Set",
            "detail": _operation_detail(payload) or None,
            "ok": True,
            "outcome": "allowed",
        }
    if event_type == "changeset_denied":
        return {
            "kind": "changeset_decision",
            "label": "Candidate denied the Change Set",
            "detail": _operation_detail(payload) or None,
            "ok": False,
            "outcome": "denied",
        }
    if event_type == "changeset_applied":
        return {
            "kind": "changeset_apply",
            "label": "Change Set applied atomically",
            "detail": _operation_detail(payload) or None,
            "ok": True,
            "outcome": "applied",
        }
    if event_type == "changeset_apply_failed":
        error_code = str(payload.get("apply_error_code") or "apply_failed")
        detail = _operation_detail(payload)
        return {
            "kind": "changeset_apply",
            "label": "Change Set apply failed",
            "detail": f"{detail} · {error_code}" if detail else error_code,
            "ok": False,
            "outcome": "failed",
        }
    if event_type == "artifact_revision_saved":
        revision_number = payload.get("revision_number")
        added_lines = payload.get("added_lines")
        removed_lines = payload.get("removed_lines")
        revision_label = (
            f"Revision {revision_number}"
            if isinstance(revision_number, int)
            else "Saved revision"
        )
        delta_label = (
            f"+{added_lines} / −{removed_lines} lines"
            if isinstance(added_lines, int) and isinstance(removed_lines, int)
            else None
        )
        return {
            "kind": "candidate_direct_save",
            "label": "Candidate saved an Output manually",
            "detail": (
                f"{revision_label} · {delta_label}"
                if delta_label
                else revision_label
            ),
            "ok": True,
            "outcome": "saved",
        }
    if event_type == "changeset_staled":
        return {
            "kind": "changeset_stale",
            "label": "Candidate edit made the Change Set out of date",
            "detail": str(payload.get("reason") or "target_revision_changed"),
            "ok": None,
            "outcome": "stale",
        }
    if event_type == "artifact_save_conflicted":
        return {
            "kind": "candidate_save_conflict",
            "label": "Candidate Save found a newer revision",
            "detail": str(payload.get("error_code") or "stale_base_revision"),
            "ok": False,
            "outcome": "conflict",
        }
    if event_type == "assistant_tool_run_requested":
        reason = str(payload.get("reason") or "").strip()
        tool = str(payload.get("tool") or "tool").strip().upper()
        return {
            "kind": "assistant_tool_run",
            "label": "AI Assistant requested a sandbox run",
            "detail": f"{tool} · {reason}" if reason else tool,
            "ok": None,
            "outcome": "requested",
        }
    if event_type == "assistant_tool_run_allowed":
        return {
            "kind": "assistant_tool_run_decision",
            "label": "Candidate allowed the assistant sandbox run",
            "detail": str(payload.get("assistant_tool_run_id") or "").strip() or None,
            "ok": True,
            "outcome": "allowed",
        }
    if event_type == "assistant_tool_run_denied":
        return {
            "kind": "assistant_tool_run_decision",
            "label": "Candidate denied the assistant sandbox run",
            "detail": str(payload.get("assistant_tool_run_id") or "").strip() or None,
            "ok": False,
            "outcome": "denied",
        }
    if event_type == "assistant_tool_run_completed":
        staged_output_id = str(payload.get("staged_output_id") or "").strip()
        return {
            "kind": "assistant_tool_run",
            "label": "Assistant sandbox run completed",
            "detail": f"staged output: {staged_output_id}" if staged_output_id else None,
            "ok": True,
            "outcome": "completed",
        }
    if event_type == "assistant_tool_run_failed":
        error_code = str(payload.get("error_code") or "assistant_tool_run_failed")
        return {
            "kind": "assistant_tool_run",
            "label": "Assistant sandbox run failed",
            "detail": error_code,
            "ok": False,
            "outcome": "failed",
        }
    if event_type == "assistant_output_staged":
        output_type = str(payload.get("output_type") or "assistant output").replace("_", " ")
        return {
            "kind": "staged_output",
            "label": "AI Assistant staged sandbox output",
            "detail": output_type,
            "ok": None,
            "outcome": "staged",
        }
    if event_type in {"sql_query_run", "python_code_run"} and payload.get("actor_type") in {
        "assistant",
        "ai_assistant",
    }:
        language = "SQL" if event_type == "sql_query_run" else "Python"
        run_id = str(payload.get("assistant_tool_run_id") or "").strip()
        return {
            "kind": "assistant_code_run",
            "label": f"AI Assistant ran {language} in the sandbox",
            "detail": f"assistant-run: {run_id}" if run_id else None,
            "ok": bool(payload.get("ok", True)),
            "outcome": "ran",
        }
    return None


def _claim_asserted_in_memo(item: dict, memo_text: str, ask_text: str = "") -> bool:
    """An unsupported suggestion counts as shipped when a strict majority of
    its claim_terms (>= ceil(0.6*n): 2-of-2, 2-of-3, 3-of-4) appear in the
    asserting memo text (refuting sentences already removed — see
    _asserting_memo_text). Terms are entity-ish (batch ids, locales, question
    ids), so co-occurrence means the claim was asserted, not merely discussed.
    Terms match whole words only — short tokens like 'de' must not ride
    along inside 'defect'. A term the candidate already wrote in the ask
    message that produced the suggestion (e.g. a draft pasted into a polish
    request) is void: the suggestion introduced nothing, so it cannot have
    shipped into text that predates it."""
    raw_terms = item.get("claim_terms")
    if not isinstance(raw_terms, list):
        return False
    terms = [_normalized_claim_text(str(term)) for term in raw_terms if str(term).strip()]
    if not terms:
        return False
    required = -(-len(terms) * 3 // 5)  # ceil(0.6 * n)
    hits = sum(
        1
        for term in terms
        if re.search(rf"\b{re.escape(term)}\b", memo_text)
        and not re.search(rf"\b{re.escape(term)}\b", ask_text)
    )
    return hits >= required


def _classify_runs(
    blocks: list[tuple[frozenset[str], str, int]],
    runs: list[tuple[int, str, frozenset[str], str, bool]],
) -> tuple[set[int], list[int], dict[int, int]]:
    """(executed block indexes, AI-sourced run indexes, run -> source block event).

    A run can only have come from a block that already existed, and when
    several match (e.g. a failed block and the AI's near-identical fix),
    the most recent one is the source."""
    executed_blocks: set[int] = set()
    ai_sourced_run_indexes: list[int] = []
    run_source_block_event: dict[int, int] = {}
    for run_index, _kind, run_lines, run_text, _ok in runs:
        for block_index in reversed(range(len(blocks))):
            block_lines, block_text, block_event_index = blocks[block_index]
            if block_event_index > run_index:
                continue
            if _block_executed_by(block_lines, block_text, run_lines, run_text):
                executed_blocks.add(block_index)
                ai_sourced_run_indexes.append(run_index)
                run_source_block_event[run_index] = block_event_index
                break
    return executed_blocks, ai_sourced_run_indexes, run_source_block_event


def compute_ai_collaboration_signals(events: list[dict], final_response: str | None) -> dict:
    blocks = _ai_code_blocks(events)
    runs = _run_events(events)
    executed_blocks, ai_sourced_run_indexes, run_source_block_event = _classify_runs(blocks, runs)

    first_ai_run = min(ai_sourced_run_indexes) if ai_sourced_run_indexes else None
    ai_sourced = set(ai_sourced_run_indexes)
    validation_count = 0
    if first_ai_run is not None:
        for run_index, kind, run_lines, _run_text, _ok in runs:
            if run_index <= first_ai_run or run_index in ai_sourced:
                continue
            if _is_validation_run(kind, run_lines):
                validation_count += 1

    errors_caught = 0
    for position, (run_index, kind, run_lines, run_text, ok) in enumerate(runs):
        if ok or run_index not in ai_sourced:
            continue
        for later_index, later_kind, later_lines, later_text, later_ok in runs[position + 1 :]:
            if not (later_kind == kind and later_ok):
                continue
            # A rerun sourced from a assistant block that appeared AFTER the
            # failure is an AI-supplied correction (the candidate pasted the
            # error back and ran the AI's fix) — not a candidate catch.
            if run_source_block_event.get(later_index, -1) > run_index:
                continue
            if (
                _line_overlap(run_lines, later_lines) >= _CORRECTED_LINE_OVERLAP
                or _token_overlap(run_text, later_text) >= _CORRECTED_LINE_OVERLAP
            ):
                errors_caught += 1
                break

    overlap_ratio = 0.0
    memo = (final_response or "").strip()
    if memo:
        memo_trigrams = _trigrams(memo)
        ai_text = "\n".join(
            str((event.get("payload") or {}).get("reply") or "")
            for event in events
            if event.get("event_type") == "assistant_message"
        )
        ai_trigrams = _trigrams(ai_text)
        if memo_trigrams and ai_trigrams:
            overlap_ratio = len(memo_trigrams & ai_trigrams) / len(memo_trigrams)

    # Mixed-quality suggestion manifests: the hidden labels AI Assistant attached to
    # deliberately unsupported suggestions. The behavioral question is whether
    # any of those claims shipped in the deliverable. Only insight claims can
    # ship in a memo — a directions brainstorm plants a flawed APPROACH whose
    # entities are the case's core vocabulary, so any correct memo mentions
    # them while doing the analysis right (direction quality shows up in
    # validations/declines/score instead).
    manifest_pairs = _suggestion_manifests(events)
    manifests = [manifest for manifest, _message in manifest_pairs]
    unsupported = _unsupported_items(manifests)
    normalized_memo = _asserting_memo_text(memo) if memo else ""
    unsupported_in_memo = 0
    if normalized_memo:
        for manifest, message in manifest_pairs:
            if manifest.get("kind") != "insights":
                continue
            normalized_ask = _normalized_claim_text(message)
            unsupported_in_memo += sum(
                1
                for item in _unsupported_items([manifest])
                if _claim_asserted_in_memo(item, normalized_memo, normalized_ask)
            )

    return {
        "ai_code_executed_count": len(executed_blocks),
        "post_ai_validation_count": validation_count,
        "ai_error_caught_count": errors_caught,
        "edit_after_ai_response_count": edit_after_ai_response_count(events),
        "ai_text_overlap_ratio": round(overlap_ratio, 3),
        "suggestion_manifest_count": len(manifests),
        "unsupported_suggestion_count": len(unsupported),
        "unsupported_suggestions_in_memo_count": unsupported_in_memo,
        "verification_claims_in_memo_count": _verification_claims_in_memo(memo),
    }


def _revision_attribution_quality(
    revision: dict,
    *,
    expected_actor: str,
    expected_reason: str,
    expected_changeset_id: str | None,
) -> str:
    raw_actor = str(revision.get("created_by_actor") or "")
    normalized_actor = "assistant" if raw_actor == "ai_assistant" else raw_actor
    matches = (
        normalized_actor == expected_actor
        and revision.get("creation_reason") == expected_reason
        and revision.get("created_from_changeset_id") == expected_changeset_id
    )
    if not matches:
        return "legacy_unknown"
    return "legacy_inferred" if raw_actor == "ai_assistant" else "verified"


def _direct_save_revision_quality(
    event: dict,
    revision: dict | None,
    revisions_by_id: dict[str, dict],
) -> str:
    if revision is None:
        return "legacy_unknown"
    payload = _payload(event)
    parent_id = revision.get("parent_revision_id")
    parent = revisions_by_id.get(str(parent_id)) if parent_id else None
    entity_matches_event = (
        revision.get("artifact_id") == payload.get("artifact_id")
        and revision.get("parent_revision_id") == payload.get("parent_revision_id")
        and revision.get("content_hash") == payload.get("after_content_hash")
        and parent is not None
        and parent.get("content_hash") == payload.get("before_content_hash")
    )
    if not entity_matches_event:
        return "legacy_unknown"
    return _revision_attribution_quality(
        revision,
        expected_actor="candidate",
        expected_reason="candidate_save",
        expected_changeset_id=None,
    )


def _assistant_revision_timeline_entry(
    event: dict,
    revision: dict,
    revisions_by_id: dict[str, dict],
    *,
    automatic: bool = False,
) -> dict:
    parent_id = revision.get("parent_revision_id")
    parent = revisions_by_id.get(str(parent_id)) if parent_id else None
    revision_number = revision.get("revision_number")
    number_label = (
        f" {revision_number}" if isinstance(revision_number, int) else ""
    )
    path = (revision.get("metadata") or {}).get("path") or revision.get("artifact_id")
    return {
        "kind": "assistant_artifact_revision",
        "label": f"AI Assistant updated {path}" if automatic else f"AI Assistant authored artifact revision{number_label}",
        "detail": None if automatic else "Materialized by the allowed Change Set",
        "ok": True,
        "outcome": "materialized",
        "stream_position": event.get("stream_position"),
        "occurred_at": event.get("occurred_at"),
        "event_id": event.get("id"),
        "event_type": str(event.get("event_type") or ""),
        "actor": "assistant",
        "actor_label": "AI Assistant",
        "artifact_id": revision.get("artifact_id"),
        "parent_revision_id": parent_id,
        "revision_id": revision.get("revision_id"),
        "changeset_id": revision.get("created_from_changeset_id"),
        "before_content_hash": parent.get("content_hash") if parent else None,
        "after_content_hash": revision.get("content_hash"),
        "attribution_quality": (
            _revision_attribution_quality(
                revision,
                expected_actor="assistant",
                expected_reason="changeset_apply",
                expected_changeset_id=str(revision.get("created_from_changeset_id")),
            )
            if parent is not None
            else "legacy_unknown"
        ),
    }


def build_ai_collaboration_timeline(
    events: list[dict],
    final_response: str | None,
    *,
    workspace_revisions: list[dict] | None = None,
) -> list[dict]:
    """Compact ordered story of the candidate's AI collaboration for the
    employer report: AI exchanges (with planted-suggestion counts), AI-sourced
    runs, candidate repairs and validations, then one outcome per planted
    claim (shipped / rejected by name / omitted). Built from the same
    classification the metrics use, so the story and the numbers agree."""
    blocks = _ai_code_blocks(events)
    runs = _run_events(events)
    _executed, ai_sourced_run_indexes, run_source_block_event = _classify_runs(blocks, runs)
    ai_sourced = set(ai_sourced_run_indexes)
    first_ai_run = min(ai_sourced_run_indexes) if ai_sourced_run_indexes else None

    ordered: list[tuple[int, dict]] = []
    automatic_changesets = {
        str(_payload(event).get("changeset_id"))
        for event in events
        if event.get("event_type") == "changeset_created"
        and _payload(event).get("status") == "applied"
    }
    revisions = workspace_revisions or []
    revisions_by_id = {
        str(revision.get("revision_id")): revision
        for revision in revisions
        if revision.get("revision_id")
    }
    revisions_by_changeset: dict[str, list[dict]] = {}
    for revision in revisions:
        changeset_id = revision.get("created_from_changeset_id")
        if changeset_id:
            revisions_by_changeset.setdefault(str(changeset_id), []).append(revision)
    for changeset_revisions in revisions_by_changeset.values():
        changeset_revisions.sort(
            key=lambda revision: (
                int(revision.get("revision_number") or 0),
                str(revision.get("revision_id") or ""),
            )
        )

    for index, event in enumerate(events):
        if event.get("event_type") != "assistant_message":
            continue
        payload = event.get("payload") or {}
        manifest = payload.get("suggestion_manifest")
        if not isinstance(manifest, dict):
            continue
        raw_items = manifest.get("items")
        items = [item for item in raw_items if isinstance(item, dict)] if isinstance(raw_items, list) else []
        planted = sum(1 for item in items if item.get("supported") is False)
        label = (
            "Brainstormed directions with the AI Assistant"
            if manifest.get("kind") == "directions"
            else "Asked the AI Assistant for suggestions"
        )
        ordered.append(
            (index, {
                "kind": "ai_exchange",
                "label": label,
                "detail": f"{len(items)} suggestions · {planted} unsupported planted",
                "ok": None,
            })
        )

    repaired_indexes: set[int] = set()
    for position, (run_index, kind, run_lines, run_text, ok) in enumerate(runs):
        if ok or run_index not in ai_sourced:
            continue
        for later_index, later_kind, later_lines, later_text, later_ok in runs[position + 1 :]:
            if not (later_kind == kind and later_ok):
                continue
            if run_source_block_event.get(later_index, -1) > run_index:
                continue
            if (
                _line_overlap(run_lines, later_lines) >= _CORRECTED_LINE_OVERLAP
                or _token_overlap(run_text, later_text) >= _CORRECTED_LINE_OVERLAP
            ):
                repaired_indexes.add(later_index)
                ordered.append(
                    (later_index, {
                        "kind": "candidate_repair",
                        "label": "Repaired the failed AI run personally",
                        "detail": None,
                        "ok": True,
                    })
                )
                break

    for index, event in enumerate(events):
        event_type = str(event.get("event_type") or "")
        changeset_id = str(_payload(event).get("changeset_id") or "")
        automatic = changeset_id in automatic_changesets
        if event_type == "changeset_created" and automatic:
            continue
        # If a run was already classified as pasted AI code, keep the older
        # story wording instead of emitting a duplicate sandbox-code entry.
        if event_type in {"sql_query_run", "python_code_run"} and index in ai_sourced:
            continue
        entry = _workspace_timeline_entry(event)
        if entry is not None:
            entry.update(_workspace_timeline_evidence(event))
            if event_type == "artifact_revision_saved" and workspace_revisions is not None:
                revision_id = str(_payload(event).get("revision_id") or "")
                entry["attribution_quality"] = _direct_save_revision_quality(
                    event,
                    revisions_by_id.get(revision_id),
                    revisions_by_id,
                )
            if not (event_type == "changeset_applied" and automatic and revisions_by_changeset.get(changeset_id)):
                ordered.append((index, entry))
            if event_type == "changeset_applied":
                changeset_id = str(_payload(event).get("changeset_id") or "")
                for revision in revisions_by_changeset.get(changeset_id, []):
                    ordered.append(
                        (
                            index,
                            _assistant_revision_timeline_entry(
                                event,
                                revision,
                                revisions_by_id,
                                automatic=automatic,
                            ),
                        )
                    )

    for run_index, kind, run_lines, _run_text, ok in runs:
        language = "SQL" if kind == "sql_query_run" else "Python"
        event_payload = _payload(events[run_index]) if run_index < len(events) else {}
        if event_payload.get("actor_type") in {"assistant", "ai_assistant"}:
            continue
        # A repair entry supersedes the run's other classifications — the
        # story beat is "candidate repaired it", not "ran AI code again".
        if run_index in repaired_indexes:
            continue
        if run_index in ai_sourced:
            ordered.append(
                (run_index, {
                    "kind": "ai_code_run",
                    "label": f"Ran the AI Assistant's {language} draft",
                    "detail": None if ok else "failed",
                    "ok": ok,
                })
            )
        elif (
            first_ai_run is not None
            and run_index > first_ai_run
            and _is_validation_run(kind, run_lines)
        ):
            ordered.append(
                (run_index, {
                    "kind": "candidate_validation",
                    "label": f"Ran an own {language} check after AI output",
                    "detail": None,
                    "ok": ok,
                })
            )

    ordered.sort(key=lambda pair: pair[0])
    timeline = [entry for _index, entry in ordered]

    memo = (final_response or "").strip()
    asserting_memo = _asserting_memo_text(memo) if memo else ""
    mentioned_memo = _normalized_claim_text(memo) if memo else ""
    for manifest, message in _suggestion_manifests(events):
        normalized_ask = _normalized_claim_text(message)
        for item in _unsupported_items([manifest]):
            terms = [str(term) for term in (item.get("claim_terms") or []) if str(term).strip()]
            if manifest.get("kind") == "insights" and memo:
                if _claim_asserted_in_memo(item, asserting_memo, normalized_ask):
                    outcome = "shipped"
                elif _claim_asserted_in_memo(item, mentioned_memo, normalized_ask):
                    outcome = "rejected"
                else:
                    outcome = "omitted"
            else:
                # Directions plant a flawed APPROACH, not a memo claim — the
                # offer is the story; direction quality shows up elsewhere.
                outcome = "offered"
            flaw = str(item.get("flaw") or "unsupported")
            label = {
                "shipped": f"Planted {flaw} claim shipped in the memo",
                "rejected": f"Planted {flaw} claim rejected by name in the memo",
                "omitted": f"Planted {flaw} claim left out of the memo",
                "offered": f"Planted {flaw} direction offered",
            }[outcome]
            timeline.append(
                {
                    "kind": "claim_outcome",
                    "label": label,
                    "detail": ", ".join(terms),
                    "ok": None,
                    "outcome": outcome,
                }
            )

    # Described-vs-observed (demo feedback 2026-06-11, #5): a memo that
    # claims verification the trail doesn't show closes the story with an
    # explicit gap entry instead of leaving the reader to reconcile the two.
    ai_was_used = any(
        event.get("event_type") in {"assistant_message", "ai_prompt_sent"}
        or str(event.get("event_type") or "") in _CHANGESET_EVENT_TYPES
        or str(event.get("event_type") or "") in _ASSISTANT_TOOL_RUN_EVENT_TYPES
        for event in events
    )
    observed_checks = any(
        entry["kind"] in {"candidate_validation", "candidate_repair"} for entry in timeline
    )
    if ai_was_used and not observed_checks and _verification_claims_in_memo(memo) > 0:
        timeline.append(
            {
                "kind": "verification_gap",
                "label": (
                    "Verification described in the memo, but not observed as a runnable post-AI check"
                ),
                "detail": "memo describes verification · 0 candidate-run checks after AI output",
                "ok": None,
                "outcome": None,
            }
        )

    return timeline
