"""Raw export rows of a retired scoring protocol (L539).

A stored row of a protocol other than steps_v1 keeps its ids and provenance, exports null score-bearing fields and carries
score_status scoring_protocol_retired; other rows of the same tables carry a null score_status. The raw research
export uses retired_feedback_content, the derived research export retired_payload_row; the operator candidate-data
export uses the others.
"""

from __future__ import annotations

import json
from typing import Any

from app.db.analytics_outbox import cohort_id_for
from app.models.entities import (
    EmployerSessionViewModel,
    EvidencePacketModel,
    FairnessSmokeRunModel,
    InterpretationViewModel,
    ReportModel,
    ScoreResultModel,
    ScoreRunModel,
)
from app.models.jobs import JobRunModel
from app.models.score_promotions import ScorePromotionModel
from app.models.memory import MemoryChunkModel, MemoryEntryModel, SessionMemoryDigestModel
from app.models.sessions import SessionModel
from app.schemas.score_protocols import SCORING_PROTOCOL_RETIRED, is_retired_protocol, stored_scoring_protocol
from app.services.export_serialization import column_names, records_jsonl, serialized_row
from app.services.raw_content_retention import MOVES_CONTENT_VERSIONS
from app.services.retired_copies import (
    SCORE_ENTRY_TYPES,
    Copy,
    bundle_copy,
    digest_copy,
    entry_copy,
    fairness_copy,
    packet_protocol,
    session_copy,
)
from app.services.retired_jobs import StoredScores, retired_copy_protocol, retired_job_protocol

# The score_results columns a retired row keeps; every other column is score-bearing and exports null.
_SCORE_PROVENANCE = frozenset({
    "id", "tenant_id", "session_id", "score_run_id", "scoring_protocol", "scorer_version", "rubric_version",
    "task_family_version", "model_id", "scored_at", "tool_version_at_decision", "notice_delivered_at",
})
_PAYLOAD_MODELS = (ReportModel, EmployerSessionViewModel, InterpretationViewModel)
# The score-bearing columns of each stored copy (app.services.retired_copies); a retired row exports them null.
_COPY_COLUMNS: dict[Any, tuple[str, ...]] = {
    FairnessSmokeRunModel: ("summary",),
    EvidencePacketModel: ("packet",),
    SessionMemoryDigestModel: ("summary_text", "facts_json", "risk_signals"),
    MemoryEntryModel: ("text_content", "metadata_json"),
    MemoryChunkModel: ("text_content", "fts_document", "embedding"),
}
_STATUS_MODELS = (ScoreRunModel, ScoreResultModel, JobRunModel, *_PAYLOAD_MODELS, *_COPY_COLUMNS)
_RETIRED_SCORES = {"overall_score": None, "needs_human_review": None}


# The export-format value that research export schema 1.10 writes for a receipt whose debrief has no
# scoring_protocol key (or a null or empty one). Exported data keeps it; refusal details name such a dump unset.
KEYLESS_RECEIPT_PROTOCOL = "legacy"


def retired_feedback_content(content: dict[str, Any] | None) -> dict[str, Any] | None:
    """sessions.feedback_instance_content with each retired entry cut to its provenance and score_status.

    A moves content entry keeps its version; its tenant, session and report ids repeat the session row and the
    entry key. A served receipt {"text", "debrief"} keeps the protocol of the score that wrote its debrief, or
    KEYLESS_RECEIPT_PROTOCOL for a debrief without one. A steps_v1 receipt stays unchanged.
    """
    if not content:
        return content
    return {key: _feedback_entry(value) for key, value in content.items()}


def _feedback_entry(entry: dict[str, Any]) -> dict[str, Any]:
    if entry.get("version") in MOVES_CONTENT_VERSIONS:
        return {"version": entry["version"], "score_status": SCORING_PROTOCOL_RETIRED}
    protocol = entry["debrief"].get("scoring_protocol") or KEYLESS_RECEIPT_PROTOCOL
    if is_retired_protocol(protocol):
        return {"scoring_protocol": protocol, "score_status": SCORING_PROTOCOL_RETIRED}
    return entry


def retired_payload_row(row: Any, *, retired: bool) -> dict[str, Any]:
    """A reports, employer_analysis or interpretations row; a retired one exports no payload (L539)."""
    record = serialized_row(row)
    return {**record, "payload": None, "score_status": SCORING_PROTOCOL_RETIRED} if retired else {**record, "score_status": None}


def retired_completion_files(
    analytics: dict[str, bytes], tenant_archives: list[tuple[Any, dict[str, bytes]]]
) -> dict[str, bytes]:
    """The analytics files with the score values of retired completions cut.

    A completion row names no session or protocol. It is live only when its cohort, scorer_version and
    rubric_version match an exported steps_v1 score_results row; every other completion row is retired and exports
    null overall_score and needs_human_review. The delivery event of a retired completion keeps its delivery
    metadata and exports the same nulls in its payload. Every completion and delivery event row carries score_status.
    """
    live: set[tuple[str, str, str]] = set()
    for organization, files in tenant_archives:
        candidates = {row["id"]: row["candidate_id"] for row in _jsonl_rows(files["tables/sessions.jsonl"])}
        live.update(
            (cohort_id_for(organization.organization_id, candidates[row["session_id"]]), row["scorer_version"],
             row["rubric_version"])
            for row in _jsonl_rows(files["tables/score_results.jsonl"]) if row["scoring_protocol"] == "steps_v1"
        )
    completions, events = "analytics/analytics_score_completions.jsonl", "analytics/analytics_delivery_events.jsonl"
    rows = [
        {**row, "score_status": None} if (row["cohort_id"], row["scorer_version"], row["rubric_version"]) in live
        else {**row, **_RETIRED_SCORES, "score_status": SCORING_PROTOCOL_RETIRED}
        for row in _jsonl_rows(analytics[completions])
    ]
    retired = {row["id"] for row in rows if row["score_status"]}
    delivery = [
        {**row, "payload": {**row["payload"], **_RETIRED_SCORES}, "score_status": SCORING_PROTOCOL_RETIRED}
        if row["source_table"] == "analytics_score_completions" and row["source_id"] in retired
        else {**row, "score_status": None}
        for row in _jsonl_rows(analytics[events])
    ]
    return {**analytics, completions: records_jsonl(rows), events: records_jsonl(delivery)}


def _jsonl_rows(body: bytes) -> list[dict[str, Any]]:
    return [json.loads(line) for line in body.decode("utf-8").splitlines()]


class RetiredScoreRows:
    """The retired score rows of one tenant's candidate-data tables.

    A score_runs row is retired when its score_results row is. A reports row is retired when its embedded
    score_result is. An employer_session_views or interpretation_views row is retired unless its session has a
    served steps_v1 score (fail closed). A job_runs row is retired by retired_job_protocol; it exports
    a null result_payload. A stored copy (app.services.retired_copies) exports its score-bearing columns null; a
    memory chunk whose entry is not exported is retired when its source type holds a score (fail closed).
    """

    def __init__(
        self, score_runs: list[ScoreRunModel], score_results: list[ScoreResultModel],
        memory_entries: list[MemoryEntryModel], promotions: list[ScorePromotionModel] | None = None,
    ) -> None:
        self._runs = {row.score_run_id for row in score_results if is_retired_protocol(row.scoring_protocol)}
        self._scores = StoredScores.from_rows(score_runs, score_results, promotions or [])
        self._promotions = {row.session_id: row for row in promotions or []}
        self._entries = {
            row.id: self._copy_retired(entry_copy(row.source_entity_type, row.source_entity_id, row.metadata_json,
                                                 row.updated_at))
            for row in memory_entries
        }

    def export_objects(self, files: dict[str, bytes]) -> tuple[dict[str, bytes], list[str]]:
        """The session export objects to archive, and the paths left out.

        Every file of an export run is left out when its bundle.json names a retired or unknown score_results row,
        or when the run has no readable bundle.json (fail closed).
        """
        runs: dict[str, dict[str, bytes]] = {}
        for path, body in files.items():
            runs.setdefault(path.split("/", 3)[2], {})[path] = body
        kept: dict[str, bytes] = {}
        left_out: list[str] = []
        for run, run_files in runs.items():
            if self._bundle_live(run_files.get(f"object_storage/exports/{run}/bundle.json")):
                kept.update(run_files)
            else:
                left_out.extend(run_files)
        return kept, sorted(left_out)

    def _bundle_live(self, body: bytes | None) -> bool:
        try:
            bundle = json.loads(body) if body is not None else None
        except ValueError:
            return False
        return isinstance(bundle, dict) and not self._copy_retired(bundle_copy(bundle))

    def _copy_retired(self, copy: Copy | None) -> bool:
        return copy is not None and retired_copy_protocol(*copy, self._scores) is not None

    def table(self, model: Any, rows: list[Any], excluded: frozenset[str]) -> tuple[bytes, dict[str, Any]]:
        """The jsonl body and manifest entry of one candidate-data table."""
        records = [serialized_row(row, excluded_columns=excluded) for row in rows]
        columns = column_names(model, excluded_columns=excluded)
        if model is SessionModel:
            for record in records:
                record["feedback_instance_content"] = retired_feedback_content(record["feedback_instance_content"])
        elif model in _STATUS_MODELS:
            records = [self._record(model, row, record) for row, record in zip(rows, records, strict=True)]
            columns.append("score_status")
        entry = {"columns": columns, "excluded_credential_columns": sorted(excluded), "row_count": len(rows)}
        return records_jsonl(records), entry

    def _retired(self, model: Any, row: Any) -> bool:
        if model is ScoreRunModel:
            return row.id in self._runs
        if model is ScoreResultModel:
            return is_retired_protocol(row.scoring_protocol)
        if model is ReportModel:
            return is_retired_protocol(stored_scoring_protocol(row.payload["score_result"]))
        if model is JobRunModel:
            return retired_job_protocol(row, self._scores) is not None
        if model is FairnessSmokeRunModel:
            return self._copy_retired(fairness_copy(row.evidence_refs, row.created_at))
        if model is EvidencePacketModel:
            return packet_protocol(row.packet) is not None
        if model is SessionMemoryDigestModel:
            return self._copy_retired(digest_copy(row.session_id, row.facts_json, row.updated_at))
        if model is MemoryEntryModel:
            return self._entries[row.id]
        if model is MemoryChunkModel:
            source_type = (row.metadata_json or {}).get("source_entity_type")
            return self._entries.get(row.memory_entry_id, source_type in SCORE_ENTRY_TYPES)
        if model is EmployerSessionViewModel and row.session_id in self._scores.promotions:
            return False
        return self._copy_retired(session_copy(row.session_id, row.created_at))

    def _record(self, model: Any, row: Any, record: dict[str, Any]) -> dict[str, Any]:
        promotion = self._promotions.get(getattr(row, "session_id", None))
        if promotion is not None:
            from app.services.score_switch_exports import presented_archive_record

            record = presented_archive_record(row, record, promotion)
        if not self._retired(model, row):
            return {**record, "score_status": None}
        if model is ScoreResultModel:
            record = {key: value if key in _SCORE_PROVENANCE else None for key, value in record.items()}
        elif model in _PAYLOAD_MODELS:
            record = {**record, "payload": None}
        elif model is JobRunModel:
            record = {**record, "result_payload": None}
        elif model in _COPY_COLUMNS:
            record = {**record, **dict.fromkeys(_COPY_COLUMNS[model])}
        return {**record, "score_status": SCORING_PROTOCOL_RETIRED}
