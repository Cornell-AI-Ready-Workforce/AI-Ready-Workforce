from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Sequence
from zipfile import BadZipFile, ZipFile

from app.providers.model_catalog import MODEL_CAPABILITIES
from app.schemas.score_protocols import refuse_retired_protocol, stored_scoring_protocol
from app.services.agent_bundle_ab_context import _validated_bound_context
from app.services.agent_bundle_ab_errors import ExportValidationError
from app.services.export_serialization import served_scores_by_session


PACKET_SCHEMA = "agent_bundle_ab_packet_v1"
_SCHEMA_MEMBERS = frozenset({"README.md", "schema/events.json", "schema/records.json"})
EXPORT_LAYOUT = "per_run_record_class_jsonl"
QA_CANDIDATE_PATTERN = re.compile(r"^qa-aws-[0-9]+$")
_QA_ID_IN_TEXT = re.compile(r"\bqa-aws-[0-9]+\b")
_TOKEN_PATTERNS = (
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
    re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b"),
)
_FORBIDDEN_TOKEN_KEYS = frozenset(
    {
        "access_token",
        "api_key",
        "auth_token",
        "authorization",
        "cookie",
        "credential",
        "credentials",
        "id_token",
        "launch_token",
        "launch_token_hash",
        "magic_link_token",
        "password",
        "refresh_token",
        "secret",
        "session_token",
    }
)
_ASSISTANT_FORBIDDEN_KEYS = frozenset(
    {
        "audio",
        "audio_bytes",
        "candidate_id",
        "failure_modes",
        "participant_email",
        "participant_id",
        "quote_verified",
        "rubric",
        "score_bands",
    }
)
# Identity keys, and the reviewer-only quote_verified of a source quote event.
_ASSISTANT_EVENT_IDENTITY_KEYS = frozenset(
    {"audio", "audio_bytes", "candidate_id", "email", "participant_email", "participant_id", "quote_verified"}
)
_ASSISTANT_POLICY_KEYS = frozenset(
    {
        "assessment_mode",
        "assistant_mode",
        "candidate_workspace_direct_edit_capability_version",
        "direct_edit_capability_version",
        "evidence_only_submission",
        "final_memo_required",
        "oral_defense_required",
        "score_mode",
        "time_limit_minutes",
        "workspace_runtime",
    }
)
_EDIT_TERMS = re.compile(
    r"\b(add|change|complete|create|draft|edit|fill|fix|modify|prepare|remove|revise|update|write)\b",
    re.IGNORECASE,
)
_COMPUTE_TERMS = re.compile(
    r"\b(analy[sz]e|calculate|compare|compute|convert|count|csv|data|formula|spreadsheet|sum|total|transform|xlsx)\b",
    re.IGNORECASE,
)


class BudgetExceededError(RuntimeError):
    pass


def canonical_hash(value: Any) -> str:
    body = json.dumps(
        value,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(body).hexdigest()


def _normalized_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value).strip().lower()).strip("_")


def _assert_token_free(value: Any, *, location: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = _normalized_key(key)
            if normalized in _FORBIDDEN_TOKEN_KEYS or (
                normalized.endswith("_token") and not normalized.endswith("_tokens")
            ):
                raise ExportValidationError(f"token_scan_failed:{location}.{key}")
            _assert_token_free(item, location=f"{location}.{key}")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _assert_token_free(item, location=f"{location}[{index}]")
        return
    if isinstance(value, str) and any(pattern.search(value) for pattern in _TOKEN_PATTERNS):
        raise ExportValidationError(f"token_scan_failed:{location}")


@dataclass(frozen=True)
class VerifiedExport:
    path: Path
    archive_sha256: str
    run_id: str
    export_kind: str
    manifest: dict[str, Any]
    records: dict[str, list[dict[str, Any]]]


@dataclass(frozen=True)
class QualifiedExportPair:
    raw: VerifiedExport
    derived: VerifiedExport
    run_id: str
    completed_at: str
    qa_session_ids: tuple[str, ...]

    def with_run_metadata(self, *, run_id: str, completed_at: str) -> QualifiedExportPair:
        return replace(self, run_id=run_id, completed_at=completed_at)


@dataclass(frozen=True)
class PacketBundle:
    assistant_packets: tuple[dict[str, Any], ...]
    evaluator_packets: tuple[dict[str, Any], ...]
    historical_references: tuple[dict[str, Any], ...]


def pricing_preflight(
    pairs: Sequence[QualifiedExportPair],
    *,
    model_id: str,
    repeats: int = 5,
    hard_cap_usd: str | Decimal = "50.00",
    treatment_headroom: str | Decimal = "1.35",
) -> dict[str, Any]:
    if repeats != 5:
        raise ValueError("five_repeats_required")
    cap = BudgetLedger._money(hard_cap_usd, error="hard_cap_invalid")
    headroom = BudgetLedger._money(treatment_headroom, error="headroom_invalid")
    if headroom < 1:
        raise ValueError("headroom_invalid")
    costs: list[Decimal] = []
    cost_sources: set[str] = set()
    pricing_catalog_versions: set[str] = set()
    priced_model_ids: set[str] = set()
    for pair in pairs:
        selected_sessions = set(pair.qa_session_ids)
        for row in pair.raw.records.get("llm_calls", []):
            if row.get("session_id") not in selected_sessions or row.get("agent_type") not in {
                "assistant",
                "evaluator",
            }:
                continue
            called = str(row.get("model_id_called") or "")
            served = str(row.get("model_id_served") or "")
            priced = str(row.get("priced_model_id") or "")
            if model_id not in {called, served, priced}:
                raise BudgetExceededError("target_model_pricing_unavailable")
            cost_source = str(row.get("cost_source") or "")
            if cost_source not in {"provider_reported", "litellm_calculated"}:
                raise BudgetExceededError("pricing_unavailable")
            if row.get("cost_usd") is None:
                raise BudgetExceededError("pricing_unavailable")
            catalog_version = row.get("pricing_catalog_version")
            if cost_source == "litellm_calculated" and not catalog_version:
                raise BudgetExceededError("pricing_unavailable")
            cost = BudgetLedger._money(row["cost_usd"], error="pricing_invalid")
            costs.append(cost)
            cost_sources.add(cost_source)
            if catalog_version:
                pricing_catalog_versions.add(str(catalog_version))
            if priced:
                priced_model_ids.add(priced)
    if not costs or not priced_model_ids:
        raise BudgetExceededError("pricing_unavailable")
    historical_total = sum(costs, Decimal("0"))
    projected = historical_total * Decimal(2) * Decimal(repeats) * headroom
    maximum_per_call = max(costs) * headroom
    if projected > cap:
        raise BudgetExceededError("projected_cost_exceeds_hard_cap")
    return {
        "hard_cap_usd": str(cap),
        "historical_call_count": len(costs),
        "planned_call_count_estimate": len(costs) * 2 * repeats,
        "historical_total_cost_usd": str(historical_total),
        "treatment_headroom": str(headroom),
        "projected_cost_usd": str(projected),
        "maximum_cost_per_call_usd": str(maximum_per_call),
        "cost_sources": sorted(cost_sources),
        "priced_model_ids": sorted(priced_model_ids),
        "pricing_catalog_versions": sorted(pricing_catalog_versions),
    }


def read_verified_export(
    path: Path,
    *,
    expected_archive_sha256: str | None = None,
    expected_kind: str | None = None,
) -> VerifiedExport:
    archive_bytes = path.read_bytes()
    archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
    if expected_archive_sha256 is not None and archive_sha256 != expected_archive_sha256:
        raise ExportValidationError("archive_checksum_mismatch")
    try:
        with ZipFile(path) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ExportValidationError("duplicate_archive_member")
            if "manifest.json" not in names:
                raise ExportValidationError("manifest_missing")
            if any(
                name.startswith("/")
                or ".." in Path(name).parts
                or (name != "manifest.json" and name not in _SCHEMA_MEMBERS and not name.startswith("records/"))
                for name in names
            ):
                raise ExportValidationError("unsafe_archive_member")
            try:
                manifest = json.loads(archive.read("manifest.json"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise ExportValidationError("manifest_invalid") from exc
            if not isinstance(manifest, dict):
                raise ExportValidationError("manifest_invalid")
            if manifest.get("export_schema_version") not in {f"1.{n}" for n in range(12)}:
                raise ExportValidationError("export_schema_unsupported")
            if manifest.get("layout") != EXPORT_LAYOUT:
                raise ExportValidationError("export_layout_unsupported")
            export_kind = str(manifest.get("export_kind") or "")
            if export_kind not in {"raw", "derived"}:
                raise ExportValidationError("export_kind_invalid")
            if expected_kind is not None and export_kind != expected_kind:
                raise ExportValidationError("export_kind_mismatch")
            files = manifest.get("files")
            if not isinstance(files, dict) or set(names) != {"manifest.json", *files}:
                raise ExportValidationError("archive_member_manifest_mismatch")
            records: dict[str, list[dict[str, Any]]] = {}
            for member, metadata in sorted(files.items()):
                if not isinstance(member, str) or not isinstance(metadata, dict):
                    raise ExportValidationError("file_manifest_invalid")
                body = archive.read(member)
                if hashlib.sha256(body).hexdigest() != metadata.get("sha256"):
                    raise ExportValidationError("member_checksum_mismatch")
                if member in _SCHEMA_MEMBERS:
                    continue
                rows: list[dict[str, Any]] = []
                for line_number, line in enumerate(body.decode("utf-8").splitlines(), start=1):
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ExportValidationError(f"jsonl_invalid:{member}:{line_number}") from exc
                    if not isinstance(row, dict):
                        raise ExportValidationError(f"jsonl_object_required:{member}:{line_number}")
                    rows.append(row)
                if metadata.get("row_count") != len(rows):
                    raise ExportValidationError("row_count_mismatch")
                record_class = member.removeprefix("records/").removesuffix(".jsonl")
                records[record_class] = rows
    except BadZipFile as exc:
        raise ExportValidationError("archive_invalid") from exc
    _assert_token_free(manifest, location="manifest")
    _assert_token_free(records, location="records")
    run_id = manifest.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise ExportValidationError("run_id_missing")
    return VerifiedExport(
        path=path,
        archive_sha256=archive_sha256,
        run_id=run_id,
        export_kind=export_kind,
        manifest=manifest,
        records=records,
    )


def _required_complete_calls(calls: list[dict[str, Any]], *, session_id: str, agent_type: str) -> list[dict[str, Any]]:
    selected = [row for row in calls if row.get("session_id") == session_id and row.get("agent_type") == agent_type]
    if not selected:
        raise ExportValidationError(f"{agent_type}_call_missing:{session_id}")
    for row in selected:
        if (
            row.get("prompt_body_available") is not True
            or not isinstance(row.get("prompt_messages"), list)
            or not row["prompt_messages"]
            or not isinstance(row.get("raw_response_body"), str)
            or not row["raw_response_body"]
            or row.get("raw_body_purged_at") is not None
        ):
            raise ExportValidationError(f"{agent_type}_call_incomplete:{session_id}")
    return selected


def qualify_export_pair(
    raw_path: Path,
    derived_path: Path,
    *,
    raw_archive_sha256: str | None = None,
    derived_archive_sha256: str | None = None,
    completed_at: str,
) -> QualifiedExportPair:
    raw = read_verified_export(
        raw_path,
        expected_archive_sha256=raw_archive_sha256,
        expected_kind="raw",
    )
    derived = read_verified_export(
        derived_path,
        expected_archive_sha256=derived_archive_sha256,
        expected_kind="derived",
    )
    if raw.run_id != derived.run_id:
        raise ExportValidationError("run_id_mismatch")
    scores_by_session = served_scores_by_session(derived.records, derived.manifest, ExportValidationError)
    calls = raw.records.get("llm_calls", [])
    participants_by_id = {
        str(row.get("id")): row
        for row in raw.records.get("participants", [])
        if row.get("id") is not None
    }
    qa_session_ids: list[str] = []
    for session in raw.records.get("sessions", []):
        candidate_id = session.get("candidate_id")
        session_id = str(session.get("id") or "")
        raw_policy = session.get("policy")
        policy: dict[str, Any] = raw_policy if isinstance(raw_policy, dict) else {}
        participant = participants_by_id.get(str(policy.get("assessment_participant_id") or ""))
        participant_label = participant.get("participant_label") if participant is not None else None
        participant_session_id = participant.get("session_id") if participant is not None else None
        launch_metadata = participant.get("launch_metadata") if participant is not None else None
        external_ref = (
            launch_metadata.get("external_ref") if isinstance(launch_metadata, dict) else None
        )
        external_participant_id = (
            external_ref.get("participant_id") if isinstance(external_ref, dict) else None
        )
        direct_qa_id = isinstance(candidate_id, str) and QA_CANDIDATE_PATTERN.fullmatch(candidate_id)
        linked_qa_id = any(
            isinstance(value, str) and QA_CANDIDATE_PATTERN.fullmatch(value)
            for value in (participant_label, external_participant_id)
        )
        if not direct_qa_id and not linked_qa_id:
            continue
        if not session_id:
            raise ExportValidationError("session_id_missing")
        if linked_qa_id and str(participant_session_id or "") != session_id:
            raise ExportValidationError(f"qa_participant_session_mismatch:{session_id}")
        if session.get("status") not in {"completed", "scored"} or session.get(
            "raw_content_purged_at"
        ) is not None:
            raise ExportValidationError(f"qa_session_incomplete:{session_id}")
        messages = [row for row in raw.records.get("workspace_messages", []) if row.get("session_id") == session_id]
        if not any(row.get("role") == "candidate" for row in messages) or not any(
            row.get("role") == "assistant" for row in messages
        ):
            raise ExportValidationError(f"assistant_turn_missing:{session_id}")
        _required_complete_calls(calls, session_id=session_id, agent_type="assistant")
        _required_complete_calls(calls, session_id=session_id, agent_type="evaluator")
        if session_id not in scores_by_session:
            raise ExportValidationError(f"completed_score_missing:{session_id}")
        refuse_retired_protocol(stored_scoring_protocol(scores_by_session[session_id]))
        qa_session_ids.append(session_id)
    if not qa_session_ids:
        raise ExportValidationError("qa_session_missing")
    return QualifiedExportPair(
        raw=raw,
        derived=derived,
        run_id=raw.run_id,
        completed_at=completed_at,
        qa_session_ids=tuple(sorted(qa_session_ids)),
    )


def select_latest_three(
    pairs: list[QualifiedExportPair] | tuple[QualifiedExportPair, ...],
) -> tuple[QualifiedExportPair, QualifiedExportPair, QualifiedExportPair]:
    if len(pairs) < 3:
        raise ExportValidationError("three_complete_runs_required")
    selected = sorted(pairs, key=lambda pair: (pair.completed_at, pair.run_id), reverse=True)[:3]
    return selected[0], selected[1], selected[2]


def select_latest_for_evaluator_packets(
    pairs: list[QualifiedExportPair] | tuple[QualifiedExportPair, ...],
    *,
    minimum_packet_count: int,
) -> tuple[QualifiedExportPair, ...]:
    if minimum_packet_count <= 0:
        raise ValueError("minimum_evaluator_packet_count_invalid")
    selected: list[QualifiedExportPair] = []
    packet_count = 0
    for pair in sorted(
        pairs,
        key=lambda candidate: (candidate.completed_at, candidate.run_id),
        reverse=True,
    ):
        selected.append(pair)
        packet_count += len(pair.qa_session_ids)
        if packet_count >= minimum_packet_count:
            return tuple(selected)
    raise ExportValidationError("minimum_evaluator_packets_unavailable")


def _assistant_safe_task_capsule(snapshot: Any) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        return {}

    def project(value: Any) -> Any:
        if isinstance(value, dict):
            if value.get("candidate_visible") is False:
                return None
            result: dict[str, Any] = {}
            for key, item in value.items():
                if _normalized_key(key) in _ASSISTANT_FORBIDDEN_KEYS:
                    continue
                projected = project(item)
                if projected is not None:
                    result[str(key)] = projected
            return result
        if isinstance(value, list):
            return [item for raw in value if (item := project(raw)) is not None]
        return value

    projected = project(snapshot)
    return projected if isinstance(projected, dict) else {}


def _assistant_safe_events(events: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    def project(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: project(item)
                for key, item in value.items()
                if key not in _ASSISTANT_EVENT_IDENTITY_KEYS
            }
        if isinstance(value, list):
            return [project(item) for item in value]
        return value

    return [project(event) for event in events]


def _timestamp(row: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str):
            return value
    return ""


def _latest_revisions_before(
    revisions: list[dict[str, Any]],
    *,
    session_id: str,
    cutoff_position: int,
    events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    anchored_revision_ids = {
        str(row.get("payload", {}).get("revision_id"))
        for row in events
        if int(row.get("stream_position") or 0) < cutoff_position
        and row.get("event_type") in {"artifact_revision_saved", "changeset_applied"}
        and isinstance(row.get("payload"), dict)
        and row["payload"].get("revision_id")
    }
    latest: dict[str, dict[str, Any]] = {}
    for row in revisions:
        if row.get("session_id") != session_id:
            continue
        if row.get("content_purged_at") is not None:
            raise ExportValidationError("artifact_content_purged")
        revision_id = str(row.get("revision_id") or "")
        revision_number = int(row.get("revision_number") or 0)
        is_seed = revision_number == 1 and row.get("creation_reason") in {
            None,
            "system_seed",
            "import",
        }
        if not is_seed and revision_id not in anchored_revision_ids:
            continue
        artifact_id = str(row.get("artifact_id") or "")
        previous = latest.get(artifact_id)
        if previous is None or (
            revision_number,
            revision_id,
        ) > (
            int(previous.get("revision_number") or 0),
            str(previous.get("revision_id") or ""),
        ):
            latest[artifact_id] = row
    return [latest[key] for key in sorted(latest)]


def _event_position(row: dict[str, Any]) -> int:
    return int(row.get("stream_position") or 0)


def _session_events(events: list[dict[str, Any]], *, session_id: str) -> list[dict[str, Any]]:
    return sorted(
        [row for row in events if row.get("session_id") == session_id],
        key=_event_position,
    )


def _submission_position(events: list[dict[str, Any]]) -> int:
    positions = [
        _event_position(row)
        for row in events
        if row.get("event_type") == "session_submitted"
        and row.get("producer") == "session_lifecycle"
        and row.get("actor") == "system"
        and row.get("trust_class") == "server_authoritative"
    ]
    if not positions:
        raise ExportValidationError("session_submission_missing")
    return min(positions)


def _assistant_turns(
    events: list[dict[str, Any]], *, submission_position: int
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    starts = [
        row
        for row in events
        if row.get("event_type") == "assistant_turn_started"
        and _event_position(row) < submission_position
        and isinstance(row.get("payload"), dict)
    ]
    turns: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for start in starts:
        payload = start["payload"]
        turn_id = payload.get("assistant_turn_id")
        request_id = payload.get("request_message_id")
        # A cancelled turn is terminal but has no scoreable AI response.
        # Exclude it from the exported set instead of failing the whole
        # session's export.
        cancelled = [
            row
            for row in events
            if row.get("event_type") == "assistant_turn_cancelled"
            and _event_position(start) < _event_position(row) <= submission_position
            and isinstance(row.get("payload"), dict)
            and row["payload"].get("assistant_turn_id") == turn_id
            and row["payload"].get("request_message_id") == request_id
        ]
        if cancelled:
            continue
        terminals = [
            row
            for row in events
            if row.get("event_type") in {"assistant_turn_completed", "assistant_turn_failed"}
            and _event_position(start) < _event_position(row) <= submission_position
            and isinstance(row.get("payload"), dict)
            and row["payload"].get("assistant_turn_id") == turn_id
            and row["payload"].get("request_message_id") == request_id
        ]
        if len(terminals) != 1:
            raise ExportValidationError("assistant_turn_terminal_ambiguous")
        turns.append((start, terminals[0]))
    if not turns:
        raise ExportValidationError("assistant_turn_missing")
    return turns


def _packet(payload: dict[str, Any]) -> dict[str, Any]:
    result = dict(payload)
    result["packet_hash"] = canonical_hash(result)
    return result


def build_ab_packets(pair: QualifiedExportPair, *, source_sha: str) -> PacketBundle:
    if not re.fullmatch(r"[a-f0-9]{40,64}", source_sha):
        raise ExportValidationError("source_sha_invalid")
    records = pair.raw.records
    sessions = {
        str(row.get("id")): row for row in records.get("sessions", []) if str(row.get("id")) in pair.qa_session_ids
    }
    assistant_packets: list[dict[str, Any]] = []
    evaluator_packets: list[dict[str, Any]] = []
    historical: list[dict[str, Any]] = []
    source = {
        "run_id_hash": canonical_hash(pair.run_id),
        "raw_archive_sha256": pair.raw.archive_sha256,
        "derived_archive_sha256": pair.derived.archive_sha256,
        "source_sha": source_sha,
    }
    all_messages = records.get("workspace_messages", [])
    all_revisions = records.get("artifact_revisions", [])
    all_context = records.get("workspace_context_items", [])
    all_events = records.get("events", [])
    scores_by_session = served_scores_by_session(pair.derived.records, pair.derived.manifest, ExportValidationError)
    for session_id in pair.qa_session_ids:
        session = sessions[session_id]
        session_events = _session_events(all_events, session_id=session_id)
        submission_position = _submission_position(session_events)
        messages = sorted(
            [row for row in all_messages if row.get("session_id") == session_id],
            key=lambda row: (int(row.get("seq") or 0), _timestamp(row, "created_at")),
        )
        messages_by_id = {str(row.get("message_id")): row for row in messages}
        revisions_by_id = {
            str(row.get("revision_id")): row for row in all_revisions if row.get("session_id") == session_id
        }
        for start, terminal in _assistant_turns(
            session_events,
            submission_position=submission_position,
        ):
            start_payload = start["payload"]
            request_id = str(start_payload.get("request_message_id") or "")
            request = messages_by_id.get(request_id)
            if request is None or request.get("role") != "candidate":
                raise ExportValidationError("assistant_request_missing")
            terminal_payload = terminal.get("payload") or {}
            response_id = terminal_payload.get("assistant_message_id")
            response = messages_by_id.get(str(response_id)) if response_id else None
            if terminal.get("event_type") == "assistant_turn_completed":
                outcome_kind = terminal_payload.get("outcome_kind")
                if outcome_kind not in {"assistant_message", "change_set"}:
                    raise ExportValidationError("assistant_outcome_kind_unsupported")
                if outcome_kind == "assistant_message" and response is None:
                    raise ExportValidationError("assistant_response_missing")
            cutoff_position = _event_position(start)
            case_id = (
                "assistant-" + canonical_hash([pair.run_id, session_id, start_payload.get("assistant_turn_id")])[:20]
            )
            revisions = _latest_revisions_before(
                all_revisions,
                session_id=session_id,
                cutoff_position=cutoff_position,
                events=session_events,
            )
            artifact_ids = {row.get("artifact_id") for row in revisions}
            artifacts = [
                {key: row.get(key) for key in ("artifact_id", "artifact_type", "title", "status")}
                for row in records.get("artifacts", [])
                if row.get("session_id") == session_id and row.get("artifact_id") in artifact_ids
            ]
            packet = _packet(
                {
                    "schema": PACKET_SCHEMA,
                    "case_kind": "assistant",
                    "case_id": case_id,
                    "source": source,
                    "session_cutoff": {
                        "submission_stream_position": submission_position,
                        "input_stream_position_exclusive": cutoff_position,
                    },
                    "turn_cutoff": {
                        "request_message_id": request.get("message_id"),
                        "request_seq": request.get("seq"),
                        "assistant_turn_id": start_payload.get("assistant_turn_id"),
                    },
                    "request": request.get("body"),
                    "task_capsule": _assistant_safe_task_capsule(session.get("instrument_snapshot")),
                    "runtime_state": {
                        "policy": {
                            key: value
                            for key, value in (session.get("policy") or {}).items()
                            if key in _ASSISTANT_POLICY_KEYS
                        }
                    },
                    "history": [
                        {"role": row.get("role"), "body": row.get("body")}
                        for row in messages
                        if int(row.get("seq") or 0) < int(request.get("seq") or 0)
                    ],
                    "consumed_context": _validated_bound_context(
                        request,
                        session_id=session_id,
                        all_context=all_context,
                        revisions_by_id=revisions_by_id,
                        messages_by_id=messages_by_id,
                    ),
                    "workspace": {"artifacts": artifacts, "revisions": revisions},
                    "events": _assistant_safe_events(
                        [row for row in session_events if _event_position(row) < cutoff_position]
                    ),
                }
            )
            serialized = json.dumps(packet, sort_keys=True)
            if _QA_ID_IN_TEXT.search(serialized):
                raise ExportValidationError("assistant_packet_identity_leak")
            forbidden_key = next(
                (key for key in sorted(_ASSISTANT_FORBIDDEN_KEYS) if f'"{key}"' in serialized),
                None,
            )
            if forbidden_key is not None:
                raise ExportValidationError(
                    f"assistant_packet_forbidden_context:{forbidden_key}"
                )
            assistant_packets.append(packet)
            historical.append(
                {
                    "case_id": case_id,
                    "terminal": {
                        "event_type": terminal.get("event_type"),
                        "stream_position": _event_position(terminal),
                        "outcome_kind": terminal_payload.get("outcome_kind"),
                    },
                    "assistant_output": response.get("body") if response else None,
                }
            )

        evaluator_case_id = "evaluator-" + canonical_hash([pair.run_id, session_id])[:20]
        evaluator_packets.append(
            _packet(
                {
                    "schema": PACKET_SCHEMA,
                    "case_kind": "evaluator",
                    "case_id": evaluator_case_id,
                    "source": source,
                    "session_cutoff": {
                        "submission_stream_position": submission_position,
                    },
                    "instrument_snapshot": session.get("instrument_snapshot") or {},
                    "policy": session.get("policy") or {},
                    "events": [row for row in session_events if _event_position(row) <= submission_position],
                    "final_response": session.get("final_response"),
                    "workspace": {
                        "revisions": _latest_revisions_before(
                            all_revisions,
                            session_id=session_id,
                            cutoff_position=submission_position + 1,
                            events=session_events,
                        )
                    },
                }
            )
        )
        historical.append(
            {
                "case_id": evaluator_case_id,
                "evaluator_result": {
                    key: value
                    for key, value in scores_by_session[session_id].items()
                    if key != "session_id"
                },
            }
        )
    return PacketBundle(
        assistant_packets=tuple(assistant_packets),
        evaluator_packets=tuple(evaluator_packets),
        historical_references=tuple(historical),
    )


def tool_names_for_treatment(request: str, *, model_id: str) -> tuple[str, ...]:
    base = ("read", "glob", "grep", "question")
    wants_edit = bool(_EDIT_TERMS.search(request))
    wants_compute = bool(_COMPUTE_TERMS.search(request))
    names = list(base)
    if wants_compute:
        names.append("shell")
    if wants_edit:
        capability = MODEL_CAPABILITIES.get(model_id)
        mutation_style = capability.mutation_style if capability is not None else None
        if mutation_style == "patch":
            names.append("patch")
        elif mutation_style == "edit_write":
            names.extend(("edit", "write"))
        else:
            raise ExportValidationError(f"mutation_profile_missing:{model_id}")
    return tuple(names)


class BudgetLedger:
    def __init__(
        self,
        *,
        hard_cap_usd: str | Decimal,
        initial_spent_usd: str | Decimal = "0",
    ) -> None:
        self.hard_cap_usd = self._money(hard_cap_usd, error="hard_cap_invalid")
        if self.hard_cap_usd <= 0:
            raise ValueError("hard_cap_invalid")
        self._spent = self._money(initial_spent_usd, error="initial_spend_invalid")
        if self._spent > self.hard_cap_usd:
            raise ValueError("initial_spend_exceeds_hard_cap")
        self._reservations: dict[str, Decimal] = {}

    @staticmethod
    def _money(value: str | Decimal, *, error: str) -> Decimal:
        try:
            amount = Decimal(value)
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValueError(error) from exc
        if not amount.is_finite() or amount < 0:
            raise ValueError(error)
        return amount

    @property
    def spent_usd(self) -> Decimal:
        return self._spent

    @property
    def reserved_usd(self) -> Decimal:
        return sum(self._reservations.values(), Decimal("0"))

    @property
    def remaining_usd(self) -> Decimal:
        return self.hard_cap_usd - self._spent - self.reserved_usd

    def reserve(self, *, call_id: str, maximum_cost_usd: str | Decimal | None) -> None:
        if maximum_cost_usd is None:
            raise BudgetExceededError("unpriced_call")
        if call_id in self._reservations:
            raise ValueError("duplicate_call_reservation")
        maximum = self._money(maximum_cost_usd, error="reservation_invalid")
        if maximum > self.remaining_usd:
            raise BudgetExceededError("hard_cap_exceeded")
        self._reservations[call_id] = maximum

    def commit(self, *, call_id: str, actual_cost_usd: str | Decimal) -> None:
        reserved = self._reservations.pop(call_id, None)
        if reserved is None:
            raise ValueError("call_not_reserved")
        actual = self._money(actual_cost_usd, error="actual_cost_invalid")
        if actual > reserved:
            self._spent += actual
            raise BudgetExceededError("actual_cost_exceeds_reservation")
        self._spent += actual

    def release(self, *, call_id: str) -> None:
        if self._reservations.pop(call_id, None) is None:
            raise ValueError("call_not_reserved")


def stable_blind_mapping(*, experiment_id: str, case_id: str) -> dict[str, str]:
    digest = hashlib.sha256(f"{experiment_id}\0{case_id}".encode()).digest()
    if digest[0] & 1:
        return {"left": "arm_b", "right": "arm_a"}
    return {"left": "arm_a", "right": "arm_b"}
