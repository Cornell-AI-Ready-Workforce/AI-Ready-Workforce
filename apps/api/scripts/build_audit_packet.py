"""Build a redacted single-session audit packet from a run's raw and derived research exports."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from zipfile import ZipFile

API_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_ROOT))

if __name__ == "__main__":
    # The packet reads frozen archives only; app settings still require a database URL.
    os.environ["AIW_DATABASE_URL"] = "sqlite:///:memory:"
    os.environ["AIW_DATABASE_OWNER_URL"] = "sqlite:///:memory:"

from scripts.audit_packet_text import iso, jsonl, revision_text, text_of, utc
from app.services.instrument_snapshot import reviewer_key_text_from_snapshot
from app.schemas.score_protocols import SCORING_PROTOCOL_RETIRED
from app.services.research_exports import (
    ResearchExportSensitiveDataError,
    _assert_token_free,
    _without_confidence_fields,
)

RAW_CLASSES = (
    "participants", "sessions", "events", "workspace_messages", "workspace_tool_invocations",
    "workspace_context_items", "artifacts", "artifact_revisions", "changesets", "file_accesses",
    "llm_calls", "feedback_chat_messages",
)
DERIVED_CLASSES = ("reports", "scores", "feedback_instances")
TENANT_KEYS = frozenset({"tenant_id", "organization_id"})
LIFECYCLE_EVENTS = frozenset({"session_started", "session_submitted"})
ASSISTANT_TURN_PURPOSE = "candidate_workspace_assistant_turn"
SECTIONS = (
    "01_task_pack/", "02_interaction_log.md", "02_interaction_log.jsonl", "03_deliverables/",
    "04_assistant_prompt/", "06_scorer_prompts/", "07_scoring_outputs/",
    "08_feedback_chat.md", "manifest.json",
)
QUESTIONS = (
    "Is Delegation defined sensibly for a person who hands the whole task to the AI but keeps the decisions?",
    'Does the cited evidence support each "Ways to improve" tip?',
    "Is the task brief fair about what the organiser must draft?",
    "Does the assistant's silence on open choices (room, date, lunch) bias the Delegation score?",
)


class PacketError(RuntimeError):
    pass


class Scrubber:
    """Drop tenant keys and replace participant identities in every string."""

    def __init__(self, identities: set[str]):
        alternatives = "|".join(re.escape(value) for value in sorted(identities, key=len, reverse=True))
        self.pattern = re.compile(rf"(?<!\w)(?:{alternatives})(?!\w)", re.I) if identities else None
        self.identity_replacements = 0
        self.tenant_keys_removed = 0

    def __call__(self, value: Any) -> Any:
        if isinstance(value, dict):
            self.tenant_keys_removed += len(value.keys() & TENANT_KEYS)
            return {key: self(item) for key, item in value.items() if key not in TENANT_KEYS}
        if isinstance(value, list):
            return [self(item) for item in value]
        if isinstance(value, str) and self.pattern is not None:
            value, count = self.pattern.subn("candidate", value)
            self.identity_replacements += count
        return value


def read_export(path: Path, classes: tuple[str, ...]) -> tuple[dict, dict[str, list[dict]]]:
    with ZipFile(path) as archive:
        names = set(archive.namelist())
        missing = [name for name in ("manifest.json", *(f"records/{c}.jsonl" for c in classes)) if name not in names]
        if missing:
            raise PacketError(f"{path.name} is missing {', '.join(missing)}")
        manifest = json.loads(archive.read("manifest.json"))
        records = {
            name: [json.loads(line) for line in archive.read(f"records/{name}.jsonl").decode("utf-8").splitlines() if line]
            for name in classes
        }
    return manifest, records


def session_entry(manifest: dict, session_id: str, path: Path) -> dict:
    entries = [entry for entry in manifest.get("sessions", []) if entry.get("session_id") == session_id]
    if len(entries) != 1:
        raise PacketError(f"session {session_id} is not in {path.name}")
    return entries[0]


def participant_identities(participants: list[dict]) -> set[str]:
    identities = set()
    for row in participants:
        external = (row.get("launch_metadata") or {}).get("external_ref")
        values = [row.get("participant_email"), row.get("participant_label"),
                  *(external.values() if isinstance(external, dict) else [])]
        for value in values:
            # Short labels and P<n> pseudonyms are not identities and would match ordinary text.
            if isinstance(value, str) and len(value.strip()) > 2 and not re.fullmatch(r"P\d+", value.strip()):
                identities.add(value.strip())
    return identities


def redacted_participant(row: dict) -> dict:
    metadata = dict(row.get("launch_metadata") or {})
    if isinstance(metadata.get("external_ref"), dict):
        metadata["external_ref"] = dict.fromkeys(metadata["external_ref"], "candidate")
    return {**row, "participant_email": "candidate", "participant_label": "candidate", "launch_metadata": metadata}


def safe_relative(value: str) -> str:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts:
        raise PacketError(f"unsafe material path {value!r}")
    return path.as_posix()


def task_pack_files(session: dict, records: dict, pack_dir: Path | None) -> dict[str, str | bytes]:
    snapshot = session["instrument_snapshot"]
    files: dict[str, str | bytes] = {"01_task_pack/task_prompt.md": snapshot["task_prompt"]}
    if pack_dir is not None:
        directory = pack_dir / f"materials/attempt_{snapshot['attempt']['index']}"
        if not (directory / "reviewer/facilitator_key.md.metadata.yaml").is_file():
            raise PacketError(f"no reviewer/facilitator_key.md.metadata.yaml under {directory}")
        for metadata in sorted(directory.rglob("*.metadata.yaml")):
            source = metadata.with_name(metadata.name.removesuffix(".metadata.yaml"))
            if not source.is_file():
                raise PacketError(f"pack material {source} is missing")
            files[f"01_task_pack/{source.relative_to(directory).as_posix()}"] = source.read_bytes()
        return files
    files["01_task_pack/workspace_context_items.jsonl"] = jsonl(records["workspace_context_items"])
    # The session's frozen instrument holds the materials it ran with, including the reviewer key.
    for material in snapshot["pack"]["materials"]:
        path = safe_relative((material.get("metadata") or {}).get("path") or material["title"])
        files[f"01_task_pack/{path}"] = text_of(material["content"])
    if reviewer_key_text_from_snapshot(snapshot) is None:
        files["01_task_pack/MISSING_facilitator_key.txt"] = (
            "The session instrument has no facilitator key. Run again with --pack-dir to add it.\n"
        )
    return files


def question_for(message: dict, messages: dict, invocations: dict) -> dict:
    question_message = messages.get(message["metadata"].get("question_message_id")) or {}
    invocation = invocations.get((question_message.get("metadata") or {}).get("assistant_tool_invocation_id"))
    if invocation is None or invocation["tool_name"] != "question" or not isinstance(invocation.get("result"), dict):
        raise PacketError(f"question answer {message['message_id']} has no matching question tool invocation")
    return invocation["result"]


def message_body(message: dict, messages: dict, invocations: dict) -> str:
    metadata = message.get("metadata") or {}
    if metadata.get("interaction_type") != "question_answer":
        return message["body"]
    question = question_for(message, messages, invocations)
    lines = [f"Question: {question['prompt']}"]
    for option in question["options"]:
        mark = "x" if option["id"] == metadata.get("selected_option_id") else " "
        description = f" ({option['description']})" if option.get("description") else ""
        lines.append(f"- [{mark}] {option['label']}{description}")
    if metadata.get("free_text"):
        lines.append("- [x] Free text")
    return "\n".join(lines) + "\n\n" + message["body"]


def interaction_log(records: dict, titles: dict[str, str]) -> tuple[str, str, int]:
    messages = {row["message_id"]: row for row in records["workspace_messages"]}
    invocations = {row["invocation_id"]: row for row in records["workspace_tool_invocations"]}
    entries: list[tuple[str, int, str, dict, str, str]] = []
    for row in records["workspace_messages"]:
        entries.append((row["created_at"], row["seq"], "workspace_messages", row,
                        f"message · {row['role']} · seq {row['seq']}", message_body(row, messages, invocations)))
    for row in records["workspace_tool_invocations"]:
        arguments = row.get("arguments") or {}
        body = "\n".join(f"{key}: {text_of(arguments[key])}" for key in ("summary", "note", "path") if key in arguments)
        entries.append((row["created_at"], 0, "workspace_tool_invocations", row,
                        f"tool `{row['tool_name']}` · {row['status']}", body))
    previous: dict[str, int | None] = {}
    for row in sorted(records["artifact_revisions"], key=lambda item: (item["artifact_id"], item["revision_number"])):
        text = revision_text(row)
        prior = previous.get(row["artifact_id"], 0)
        delta = "content purged" if text is None or prior is None else f"{len(text) - prior:+d} chars"
        previous[row["artifact_id"]] = None if text is None else len(text)
        entries.append((row["created_at"], row["revision_number"], "artifact_revisions", row,
                        f"revision · {title(titles, row['artifact_id'])} · r{row['revision_number']}"
                        f" · by {row['created_by_actor']} · {delta}", ""))
    for row in records["changesets"]:
        entries.append((row["created_at"], 0, "changesets", row,
                        f"changeset · {row['status']} · by {row['created_by_actor']}", row["summary"]))
    for row in records["file_accesses"]:
        payload = row.get("payload") or {}
        opened = payload.get("path") or payload.get("title") or text_of(payload)
        entries.append((row["occurred_at"], row["stream_position"], "file_accesses", row,
                        f"{row['event_type']} · {opened} · trigger: {payload.get('trigger')}", ""))
    for row in records["events"]:
        if row["event_type"] in LIFECYCLE_EVENTS:
            entries.append((row["occurred_at"], row["stream_position"], "events", row, row["event_type"], ""))
    entries.sort(key=lambda entry: (utc(entry[0]), entry[1]))
    markdown = ["# Interaction log", ""]
    for at, _seq, _name, _row, header, body in entries:
        markdown += [f"## {iso(at)} · {header}", ""] + ([body, ""] if body else [])
    originals = [{"record_class": name, "record": row} for _at, _seq, name, row, _header, _body in entries]
    return "\n".join(markdown), jsonl(originals), len(entries)


def title(titles: dict[str, str], artifact_id: str) -> str:
    if artifact_id not in titles:
        raise PacketError(f"artifact {artifact_id} is not in the export")
    return titles[artifact_id]


def deliverable_files(records: dict, titles: dict[str, str]) -> tuple[dict[str, str], int]:
    submitted = [row for row in records["events"] if row["event_type"] == "session_submitted"]
    if len(submitted) != 1:
        raise PacketError(f"session has {len(submitted)} session_submitted events; expected 1")
    links = submitted[0]["payload"].get("workspace_deliverables")
    if not links:
        raise PacketError("session_submitted has no workspace_deliverables")
    revisions = {row["revision_id"]: row for row in records["artifact_revisions"]}
    files, rows = {}, []
    for link in links:
        revision = revisions.get(link["revision_id"])
        text = revision_text(revision) if revision is not None else None
        if text is None:
            raise PacketError(f"deliverable revision {link['revision_id']} is missing or purged")
        files[f"03_deliverables/{safe_relative(link['deliverable_key'])}.md"] = text
        rows.append({"deliverable_key": link["deliverable_key"],
                     "artifact_title": title(titles, revision["artifact_id"]), "revision": revision})
    files["03_deliverables/deliverables.jsonl"] = jsonl(rows)
    return files, len(rows)


def assistant_prompt_files(records: dict) -> tuple[dict[str, str], dict]:
    personas = {row["payload"]["assistant_persona"] for row in records["events"]
                if row["event_type"].startswith("assistant_turn_") and "assistant_persona" in row["payload"]}
    if len(personas) != 1:
        raise PacketError(f"assistant_turn_* events name {len(personas)} assistant personas; expected 1")
    calls = [row for row in records["llm_calls"] if row["purpose"] == ASSISTANT_TURN_PURPOSE]
    if not calls:
        raise PacketError(f"no {ASSISTANT_TURN_PURPOSE} llm_calls row for the session")
    call = min(calls, key=lambda row: utc(row["created_at"]))
    params = call["request_params"]
    effort = params.get("reasoning_effort") or (params.get("extra_body") or {}).get("reasoning_effort")
    files = {
        "04_assistant_prompt/persona.txt": personas.pop() + "\n",
        "04_assistant_prompt/model.txt": (f"model_id_called: {call['model_id_called']}\n"
                                          f"model_id_served: {call['model_id_served']}\n"
                                          f"reasoning_effort: {effort or 'not in request_params'}\n"),
    }
    if not call["prompt_body_available"]:
        files["04_assistant_prompt/PROMPT_PURGED.txt"] = f"llm_call {call['id']}: prompt body purged or never persisted.\n"
    else:
        systems = [message["content"] for message in call["prompt_messages"] if message["role"] == "system"]
        if not systems:
            raise PacketError(f"llm_call {call['id']} has no system message")
        files["04_assistant_prompt/system_prompt.txt"] = text_of(systems[0])
    return files, call


def scorer_prompt_files(calls: list[dict]) -> dict[str, str]:
    files = {}
    for call in calls:
        if call["call_ordinal"] is None:
            raise PacketError(f"scorer llm_call {call['id']} has no call_ordinal")
        purpose = re.sub(r"[^A-Za-z0-9_.-]", "_", call["purpose"])
        header = "\n".join(f"{key}: {call[key]}" for key in (
            "purpose", "dimension", "call_ordinal", "model_id_served", "job_id", "score_run_id", "created_at"))
        prompt = ("\n\n".join(f"--- {message['role']} ---\n{text_of(message['content'])}" for message in call["prompt_messages"])
                  if call["prompt_body_available"] else "PROMPT PURGED")
        response = "RESPONSE PURGED" if call.get("raw_body_purged_at") else call["raw_response_body"]
        files[f"06_scorer_prompts/{call['call_ordinal']:03d}-{purpose}.txt"] = (
            f"{header}\n\n=== PROMPT MESSAGES ===\n\n{prompt}\n\n=== RAW RESPONSE ===\n\n{response}\n")
    return files


def feedback_chat_markdown(messages: list[dict]) -> str:
    lines = ["# Feedback chat", ""]
    if not messages:
        lines.append("No feedback chat messages for this session.")
    for row in sorted(messages, key=lambda item: utc(item["created_at"])):
        lines += [f"## {iso(row['created_at'])} · {row['role']} · {row['status']}", "", row["text"], ""]
    return "\n".join(lines)


def assert_token_free(files: dict[str, str | bytes]) -> None:
    for path, body in files.items():
        text = body if isinstance(body, str) else body.decode("utf-8", errors="replace")
        if path.endswith(".jsonl"):
            value: Any = [json.loads(line) for line in text.splitlines() if line]
        elif path.endswith(".json"):
            value = json.loads(text)
        else:
            value = text
        try:
            _assert_token_free(value, location=path)
        except ResearchExportSensitiveDataError as exc:
            raise PacketError(f"token-like value at {exc.location}; no packet written") from None


def build_packet(*, raw_path: Path, derived_path: Path, session_id: str, out: Path,
                 pack_dir: Path | None = None) -> dict[str, Any]:
    if out.exists() and any(out.iterdir()):
        raise PacketError(f"{out} is not empty")
    raw_manifest, raw = read_export(raw_path, RAW_CLASSES)
    derived_manifest, derived = read_export(derived_path, DERIVED_CLASSES)
    participant_id = session_entry(raw_manifest, session_id, raw_path)["participant_id"]
    session_entry(derived_manifest, session_id, derived_path)

    scrub = Scrubber(participant_identities(raw["participants"]))
    rows_dropped: dict[str, int] = {}

    def keep(name: str, rows: list[dict], key: str = "session_id", value: str = session_id) -> list[dict]:
        kept = [row for row in rows if row.get(key) == value]
        rows_dropped[name] = len(rows) - len(kept)
        return scrub(kept)

    participants = keep("participants", raw["participants"], key="id", value=participant_id)
    sessions = keep("sessions", raw["sessions"], key="id")
    if len(participants) != 1 or len(sessions) != 1:
        raise PacketError(f"session {session_id} needs exactly one participant and one session row")
    participant, session = redacted_participant(participants[0]), sessions[0]
    records = {name: keep(name, raw[name]) for name in RAW_CLASSES if name not in {"participants", "sessions"}}
    scoring = {name: _without_confidence_fields(keep(f"derived.{name}", derived[name])) for name in DERIVED_CLASSES}

    if len(scoring["reports"]) != 1:
        raise PacketError(f"session {session_id} has no report in {derived_path.name}")
    report = scoring["reports"][0]
    if report["score_status"] == SCORING_PROTOCOL_RETIRED:
        raise PacketError(f"session {session_id} has a retired score: {SCORING_PROTOCOL_RETIRED}")
    score_run_id = report["payload"]["score_result"]["score_run_id"]
    score_rows = [row for row in scoring["scores"] if row["score_run_id"] == score_run_id]
    # Ordinals restart per score run, so a retried job's earlier runs stay out.
    scorer_calls = sorted((row for row in records["llm_calls"] if row["score_run_id"] == score_run_id),
                          key=lambda row: row["call_ordinal"] if row["call_ordinal"] is not None else -1)
    if len(score_rows) != 1 or not scorer_calls:
        raise PacketError(f"score run {score_run_id} needs one scores row and its llm_calls")
    score = score_rows[0]

    titles = {row["artifact_id"]: row["title"] for row in records["artifacts"]}
    log_markdown, log_jsonl, log_count = interaction_log(records, titles)
    deliverables, deliverable_count = deliverable_files(records, titles)
    assistant_files, assistant_call = assistant_prompt_files(records)
    snapshot = session["instrument_snapshot"]
    files: dict[str, str | bytes] = {
        **task_pack_files(session, records, pack_dir),
        "02_interaction_log.md": log_markdown,
        "02_interaction_log.jsonl": log_jsonl,
        **deliverables,
        **assistant_files,
        **scorer_prompt_files(scorer_calls),
        **{f"07_scoring_outputs/{name}.jsonl": jsonl(rows) for name, rows in scoring.items()},
        "08_feedback_chat.md": feedback_chat_markdown(records["feedback_chat_messages"]),
    }
    sources = {label: {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
               for label, path in (("raw", raw_path), ("derived", derived_path))}
    generated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    readme = [
        "# Audit packet", "", "| Field | Value |", "| --- | --- |",
        f"| Session | {session_id} |",
        f"| Arm | {session['policy'].get('feedback_condition') or 'not set (runtime treats as ai_feedback)'} |",
        f"| Task family | {snapshot['task_family']['id']} |",
        f"| Task family version | {snapshot['task_family']['version']} |",
        f"| Scorer version | {score['scorer_version']} |",
        f"| Assistant persona | {files['04_assistant_prompt/persona.txt'].strip()} |",
        f"| Assistant model | {assistant_call['model_id_served']} |",
        f"| Scorer model | {score['model_id']} |",
        f"| Generated at | {generated_at} |",
        *(f"| {source['file']} sha256 | {source['sha256']} |" for source in sources.values()),
        "", "## Sections", "", *(f"- `{section}`" for section in SECTIONS),
        "", "## Questions", "", *(f"{index}. {question}" for index, question in enumerate(QUESTIONS, 1)), "",
    ]
    files["README.md"] = "\n".join(readme)
    counts = {
        "01_task_pack_files": sum(path.startswith("01_task_pack/") for path in files),
        "02_interaction_log_entries": log_count,
        "03_deliverables": deliverable_count,
        "04_assistant_prompt_files": len(assistant_files),
        "06_scorer_prompts": len(scorer_calls),
        "07_scoring_outputs": {name: len(rows) for name, rows in scoring.items()},
        "08_feedback_chat_messages": len(records["feedback_chat_messages"]),
    }
    files["manifest.json"] = json.dumps({
        "session_id": session_id,
        "generated_at": generated_at,
        "sources": sources,
        "sections": counts,
        "participant": participant,
        "redaction": {
            "rows_dropped_from_other_sessions": rows_dropped,
            "participant_fields_replaced": ["participant_email", "participant_label", "launch_metadata.external_ref"],
            "identity_replacements": scrub.identity_replacements,
            "tenant_keys_removed": scrub.tenant_keys_removed,
            "token_free_check": "passed",
        },
    }, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    assert_token_free(files)
    for path, body in files.items():
        target = out / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(body if isinstance(body, bytes) else body.encode("utf-8"))
    return counts


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path, required=True)
    parser.add_argument("--derived", type=Path, required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--pack-dir", type=Path)
    args = parser.parse_args(argv)
    try:
        counts = build_packet(raw_path=args.raw, derived_path=args.derived, session_id=args.session,
                              out=args.out, pack_dir=args.pack_dir)
    except PacketError as exc:
        raise SystemExit(f"build_audit_packet: {exc}") from None
    print(json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    main()
