"""The final file access fact of steps dil_6 and dil_7 for one Task 1 session (S11 feedback chat).

final_reads builds the packet and code facts with score_session's prepare_session, with no
model call and none of score_session's other checks. It returns the acts that the
final_file_access code rule reads: for each final file the AI changed, the person's opens,
views, edits and restores after the AI's last change to it.
"""

from collections.abc import Mapping

from aiw_scoring.engine_packet import SessionRecords
from aiw_scoring.engine_score import check_facts, facts_overlay, prepare_session
from aiw_scoring.rubric import DIMENSIONS


def final_reads(records: SessionRecords, *, facts: Mapping, rubric) -> dict[str, list[str]]:
    """Map each AI-changed final file's revision id to the kinds of its reads, in trace order."""
    binding = rubric.binding
    if binding is None:
        raise ValueError("engine_score_binding_required")
    if records.task != 1:
        raise ValueError("final_reads_task1_only")
    effective = check_facts(rubric, records.task, facts, facts_overlay(binding))
    prepared = prepare_session(
        records, rubric=rubric, effective=effective, dimension_order=DIMENSIONS
    )
    code, parsed = prepared.context["code_facts"], prepared.parsed
    kinds = {entry["id"]: entry["kind"] for entry in parsed["trace"]}
    finals: dict[str, list[str | None]] = {}
    for entry in parsed["final"]:
        finals.setdefault(entry["deliverable"], []).append(entry["revision_uuid"])
    reads = {}
    for doc, changed in code["changed_by_ai"].items():
        if not changed:
            continue
        found = finals.get(doc, [])
        if len(found) != 1 or found[0] is None:
            raise ValueError("final_reads_revision_missing")
        reads[found[0]] = [kinds[act] for act in code["reads_after"][doc]]
    return reads
