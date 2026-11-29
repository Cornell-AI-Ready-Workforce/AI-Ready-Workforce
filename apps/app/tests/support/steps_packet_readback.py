"""Rebuild the steps_v1 packet of a Task 1 browser session from its raw ZIP rows, as the live scorer renders it.

evidence_readback.py puts apps/api on the import path before it imports this module.
"""
from __future__ import annotations

from aiw_scoring.engine_api import (SessionRecords, check_facts, entry_sha256, facts_overlay, final_reads,
                                    prepare_session)
from aiw_scoring.engine_packet import TABLES
from app.services.steps_binding import resolve_session_binding


def task1_packet(raw, session_id, participant_id, record):
    """The packet text, its parse_packet form and its final_reads for one Task 1 session.

    raw maps each raw ZIP record name to its rows. record is the served steps_v1 session_record, whose
    dimension order names the packet header order, as score_steps passes it to score_session.
    """
    sessions = [row for row in raw["sessions"] if row["id"] == session_id]
    records = SessionRecords(session_id=session_id, task=1, person_key=participant_id, sessions=sessions,
                             **{name: [row for row in raw[name] if row["session_id"] == session_id] for name in TABLES})
    resolved = resolve_session_binding(sessions[0]["instrument_snapshot"])
    effective = check_facts(resolved.rubric, 1, resolved.facts[1], facts_overlay(resolved.rubric.binding))
    prepared = prepare_session(records, rubric=resolved.rubric, effective=effective,
                               dimension_order=record["dimension_order"])
    return prepared.packet.text, prepared.parsed, final_reads(records, facts=resolved.facts[1], rubric=resolved.rubric)


def task1_entry_sha256(session_id, record):
    """The entry_sha256 of a Task 1 record, from the fields that session_entry hashes."""
    keys = ("order_rule", "dimension_order", "packet_sha256", "dimensions")
    return entry_sha256({"session_id": session_id, "task": 1, **{key: record[key] for key in keys}})
