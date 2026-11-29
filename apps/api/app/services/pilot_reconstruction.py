from __future__ import annotations

import hashlib
import html
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zipfile import BadZipFile, ZipFile


RECONSTRUCTION_SCHEMA_VERSION = "pilot_reconstruction_v1"
# Keep this standalone reader independent of the export builder's database imports.
_SCHEMA_MEMBERS = frozenset({"README.md", "schema/events.json", "schema/records.json"})
_TOKEN_KEYS = frozenset(
    {
        "access_token", "api_key", "auth_token", "authorization", "cookie", "credential",
        "credentials", "id_token", "launch_token", "launch_token_hash", "magic_link_token",
        "password", "refresh_token", "secret", "session_token", "set_cookie", "token",
    }
)
_PII_KEYS = frozenset(
    {
        "candidate_id", "created_by_subject", "email", "external_ref", "launch_metadata",
        "name", "participant_email", "participant_label",
    }
)
_TOKEN_PATTERNS = (
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(r"(?:[?&]|\b)(?:access_token|auth|launch_token|magic_link_token|token)=[^\s&#]+", re.IGNORECASE),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
)
_EMAIL_PATTERN = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
_REQUIRED_RAW_RECORD_CLASSES = frozenset(
    {
        "artifact_revisions",
        "artifacts",
        "changesets",
        "deliverables",
        "events",
        "llm_calls",
        "participants",
        "sessions",
        "submissions",
        "workspace_dictation_recordings",
        "workspace_messages",
        "workspace_tool_invocations",
    }
)
_REQUIRED_DERIVED_RECORD_CLASSES = frozenset(
    {
        "cross_attempt_links",
        "employer_analysis",
        "reaction_responses",
        "scores",
    }
)


class PilotReconstructionError(RuntimeError):
    dependency_state = "invalid"


@dataclass(frozen=True)
class _Archive:
    manifest: dict[str, Any]
    records: dict[str, list[dict[str, Any]]]
    sha256: str


def _key(value: object) -> str:
    value = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", str(value).strip())
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def _scan_tokens(value: Any, location: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = _key(key)
            if normalized in _TOKEN_KEYS or normalized.endswith("_credential") or (
                normalized.endswith("_token") and not normalized.endswith("_tokens")
            ):
                raise PilotReconstructionError(f"sensitive authentication material at {location}.{key}")
            _scan_tokens(item, f"{location}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _scan_tokens(item, f"{location}[{index}]")
    elif isinstance(value, str) and any(pattern.search(value) for pattern in _TOKEN_PATTERNS):
        raise PilotReconstructionError(f"sensitive authentication material at {location}")


def _read_archive(path: Path, expected_kind: str) -> _Archive:
    try:
        body = path.read_bytes()
        with ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or "manifest.json" not in names:
                raise PilotReconstructionError(f"{expected_kind} archive has an invalid member list")
            manifest = json.loads(archive.read("manifest.json"))
            if not isinstance(manifest, dict) or manifest.get("export_kind") != expected_kind:
                raise PilotReconstructionError(f"expected a {expected_kind} research archive")
            if (
                manifest.get("export_schema_version") not in {f"1.{n}" for n in range(12)}
                or manifest.get("layout") != "per_run_record_class_jsonl"
            ):
                raise PilotReconstructionError(
                    f"{expected_kind} archive has an unsupported schema or layout"
                )
            if manifest.get("checksums_scope") != "all archive members except manifest.json":
                raise PilotReconstructionError(f"{expected_kind} archive has an unsupported checksum scope")
            files = manifest.get("files")
            if not isinstance(files, dict) or set(names) != {"manifest.json", *files}:
                raise PilotReconstructionError(f"{expected_kind} archive manifest does not match its members")
            records: dict[str, list[dict[str, Any]]] = {}
            for member, metadata in sorted(files.items()):
                if (
                    not isinstance(member, str)
                    or (member not in _SCHEMA_MEMBERS and (
                        not member.startswith("records/") or not member.endswith(".jsonl")
                    ))
                    or ".." in Path(member).parts
                ):
                    raise PilotReconstructionError(f"invalid archive member {member!r}")
                member_body = archive.read(member)
                if not isinstance(metadata, dict) or metadata.get("sha256") != hashlib.sha256(member_body).hexdigest():
                    raise PilotReconstructionError(f"checksum mismatch for {member}")
                if member in _SCHEMA_MEMBERS:
                    continue
                rows = []
                for line_number, line in enumerate(member_body.decode("utf-8").splitlines(), 1):
                    if not line:
                        continue
                    row = json.loads(line)
                    if not isinstance(row, dict):
                        raise PilotReconstructionError(f"invalid JSON object at {member}:{line_number}")
                    rows.append(row)
                if metadata.get("row_count") != len(rows):
                    raise PilotReconstructionError(f"row count mismatch for {member}")
                records[member.removeprefix("records/").removesuffix(".jsonl")] = rows
    except PilotReconstructionError:
        raise
    except (BadZipFile, OSError, UnicodeDecodeError, json.JSONDecodeError, KeyError) as exc:
        raise PilotReconstructionError(f"cannot verify {expected_kind} archive: {type(exc).__name__}") from exc
    _scan_tokens(manifest, f"{expected_kind}.manifest")
    _scan_tokens(records, f"{expected_kind}.records")
    return _Archive(manifest=manifest, records=records, sha256=hashlib.sha256(body).hexdigest())


def _pii_values(value: Any) -> set[str]:
    if isinstance(value, dict):
        return {
            item
            for key, child in value.items()
            if _key(key) in _PII_KEYS
            for item in ([child] if isinstance(child, str) and child else [])
        } | {item for child in value.values() for item in _pii_values(child)}
    if isinstance(value, list):
        return {item for child in value for item in _pii_values(child)}
    return set()


def _safe(value: Any, pii_values: set[str]) -> Any:
    if isinstance(value, dict):
        return {
            str(key): _safe(item, pii_values)
            for key, item in value.items()
            if _key(key) not in _PII_KEYS
        }
    if isinstance(value, list):
        return [_safe(item, pii_values) for item in value]
    if isinstance(value, str):
        for pii in sorted(pii_values, key=len, reverse=True):
            value = value.replace(pii, "[direct candidate PII excluded]")
        value = _EMAIL_PATTERN.sub("[direct candidate PII excluded]", value)
    return value


def _session_status(session_id: str, raw: _Archive, derived: _Archive) -> str:
    rows = [
        row
        for archive in (raw, derived)
        for records in archive.records.values()
        for row in records
        if str(row.get("session_id", "")) == session_id
    ]
    if any(value for row in rows for key, value in row.items() if _key(key).endswith("purged_at")) or any(
        row.get("event_type") == "raw_content_purged"
        for row in raw.records.get("events", [])
        if str(row.get("session_id", "")) == session_id
    ):
        return "purged"
    llm_rows = [row for row in raw.records.get("llm_calls", []) if str(row.get("session_id", "")) == session_id]
    if any(row.get("prompt_body_available") is False for row in llm_rows):
        return "legacy_unknown"
    if (
        not _REQUIRED_RAW_RECORD_CLASSES <= raw.records.keys()
        or not _REQUIRED_DERIVED_RECORD_CLASSES <= derived.records.keys()
    ):
        return "incomplete"
    if not any(str(row.get("id")) == session_id for row in raw.records["sessions"]):
        return "incomplete"
    return "complete_for_pilot_reconstruction"


def reconstruct_pilot(raw_archive: Path, derived_archive: Path) -> tuple[str, dict[str, Any]]:
    raw = _read_archive(Path(raw_archive), "raw")
    derived = _read_archive(Path(derived_archive), "derived")
    if raw.manifest.get("run_id") != derived.manifest.get("run_id"):
        raise PilotReconstructionError("raw and derived archives have different run ids")
    raw_sessions = raw.manifest.get("sessions")
    derived_sessions = derived.manifest.get("sessions")
    if not isinstance(raw_sessions, list) or not isinstance(derived_sessions, list):
        raise PilotReconstructionError("raw and derived session manifests do not match")
    if any(not isinstance(item, dict) for item in [*raw_sessions, *derived_sessions]):
        raise PilotReconstructionError("invalid session manifest")
    if [{key: value for key, value in item.items() if key != "event_digest"} for item in raw_sessions] != [
        {key: value for key, value in item.items() if key != "event_digest"} for item in derived_sessions
    ]:
        raise PilotReconstructionError("raw and derived session manifests do not match")

    derived_by_session = {item.get("session_id"): item for item in derived_sessions}
    sessions = []
    for item in sorted(raw_sessions, key=lambda row: (str(row.get("attempt_group_id")), row.get("attempt_index") or 0)):
        if not isinstance(item, dict) or not item.get("session_id") or item.get("attempt_index") not in {1, 2}:
            raise PilotReconstructionError("invalid session manifest")
        sessions.append({
            "session_id": str(item["session_id"]),
            "attempt_group_id": item.get("attempt_group_id"),
            "attempt_index": item["attempt_index"],
            "attempt_role": item.get("attempt_role"),
            "dependency_state": _session_status(str(item["session_id"]), raw, derived),
        })
        derived_digest = derived_by_session[item["session_id"]].get("event_digest")
        if item.get("event_digest") != derived_digest:
            sessions[-1]["event_digest_mismatch"] = {"raw": item.get("event_digest"), "derived": derived_digest}
    groups: dict[str, set[int]] = {}
    for session in sessions:
        groups.setdefault(str(session["attempt_group_id"]), set()).add(session["attempt_index"])
    dispositions = {
        group: "paired_A1_A2" if attempts == {1, 2} else "A1_only" if attempts == {1} else "invalid"
        for group, attempts in sorted(groups.items())
    }
    if "invalid" in dispositions.values():
        raise PilotReconstructionError("invalid attempt pairing")

    completeness = {
        "schema_version": RECONSTRUCTION_SCHEMA_VERSION,
        "run_id": raw.manifest["run_id"],
        "archive_verification": {
            "raw": {"verified": True, "sha256": raw.sha256},
            "derived": {"verified": True, "sha256": derived.sha256},
        },
        "attempt_groups": dispositions,
        "sessions": sessions,
    }
    pii_values = _pii_values(raw.manifest) | _pii_values(raw.records) | _pii_values(derived.records)
    sections = []
    for kind, archive in (("Raw", raw), ("Derived", derived)):
        for record_class, rows in sorted(archive.records.items()):
            if record_class in {"participants", "participant_context"}:
                continue
            rendered = html.escape(
                json.dumps(_safe(rows, pii_values), ensure_ascii=False, indent=2, sort_keys=True)
            )
            sections.append(f"<h3>{kind}: {html.escape(record_class)}</h3><pre>{rendered}</pre>")
    summary = html.escape(json.dumps(completeness, ensure_ascii=False, indent=2, sort_keys=True))
    report = (
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>Pilot reconstruction</title></head>"
        "<body><h1>Pilot reconstruction</h1>"
        "<p>Operator-only reconstruction from verified archives. Available events are server-ordered and retain their explicit trust class. "
        "This report does not represent unsaved typing, every click, screen state, or exact model requests. Open or dwell events do not establish comprehension, and task differences do not establish causal effects.</p>"
        f"<h2>Completeness</h2><pre>{summary}</pre><h2>Available records</h2>{''.join(sections)}</body></html>"
    )
    _scan_tokens(report, "rendered report")
    return report, completeness


def write_pilot_reconstruction(
    raw_archive: Path, derived_archive: Path, html_output: Path, completeness_output: Path
) -> None:
    report, completeness = reconstruct_pilot(raw_archive, derived_archive)
    html_output.write_text(report, encoding="utf-8")
    completeness_output.write_text(
        json.dumps(completeness, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
