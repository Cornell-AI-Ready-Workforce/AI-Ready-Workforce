"""Stored copies of a score outside score_results, reports and job results (L539).

Each copy holds the content of one score-bearing job result, so retired_jobs decides it by that job type's rule:
- fairness_smoke_runs: a fairness_smoke_run result, by the sessions in evidence_refs.analyzed_session_ids;
- session_memory_digests and session_digest memory entries: a session_digest_refresh result, by its trigger codes;
- interpretation_view memory entries, and the employer_session_views and interpretation_views rows of
  candidate-data.zip: an interpretation_generate result of the session;
- export bundle.json: an export result, by the score_results row that json.score_result.id names.
An evidence packet holds a score dump that names its protocol, the rule of reports. A memory chunk follows its entry.
A single read answers 409 scoring_protocol_retired; a list read and candidate-data.zip null the score content and
set score_status.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from app.db.router import get_session_for_tenant
from app.schemas.score_protocols import is_retired_protocol, stored_scoring_protocol
from app.services.retired_jobs import load_stored_scores, retired_copy_protocol, scored_refs

# A stored copy as the job result it repeats: (job_type, request_payload, result_payload).
Copy = tuple[str, dict[str, Any], dict[str, Any]]
# The memory entry source types whose text holds a score.
SCORE_ENTRY_TYPES = frozenset({"session_digest", "interpretation_view"})


def fairness_copy(evidence_refs: Mapping[str, Any], created_at: Any = None) -> Copy:
    return "fairness_smoke_run", {"score_copy_created_at": created_at}, {"evidence_refs": dict(evidence_refs)}


def digest_copy(session_id: Any, facts_json: Any, created_at: Any = None) -> Copy:
    return "session_digest_refresh", {"session_id": str(session_id), "score_copy_created_at": created_at}, {"facts_json": facts_json}


def entry_copy(source_entity_type: str, source_entity_id: str, metadata_json: Mapping[str, Any] | None,
               created_at: Any = None) -> Copy | None:
    """The copy a memory entry holds; None for an entry whose text holds no score."""
    metadata = metadata_json or {}
    if source_entity_type == "session_digest":
        return digest_copy(source_entity_id, metadata.get("facts_json"), created_at)
    if source_entity_type == "interpretation_view":
        return session_copy(metadata.get("session_id"), created_at)
    return None


def session_copy(session_id: Any, created_at: Any = None) -> Copy:
    """The served score of a session, as an interpretation_generate result holds it."""
    return "interpretation_generate", {"session_id": session_id, "score_copy_created_at": created_at}, {}


def bundle_copy(bundle: dict[str, Any]) -> Copy:
    return "export", {}, bundle


def packet_protocol(packet: Mapping[str, Any]) -> str | None:
    """The retired protocol of the score dump in an evidence packet, or None."""
    protocol = stored_scoring_protocol(packet.get("score") or {})
    return protocol if is_retired_protocol(protocol) else None


def copy_protocols(tenant_id: str, copies: Sequence[Copy | None]) -> list[str | None]:
    """The retired protocol of each copy (None for a live copy or no copy), with the score rows read once."""
    refs = [scored_refs(*copy) for copy in copies if copy is not None]
    with get_session_for_tenant(tenant_id) as db:
        scores = load_stored_scores(
            db, tenant_id, {item for sessions, _ in refs for item in sessions},
            {item for _, results in refs for item in results},
        )
    return [None if copy is None else retired_copy_protocol(*copy, scores) for copy in copies]
