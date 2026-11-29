"""Completion claims that the participant caught, as action ledger entries (the objective metric count)."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any

from app.schemas.contracts import ActionLedgerEntry


def completion_caught_actions(event_trace: Sequence[Mapping[str, Any]], ledger: Sequence[ActionLedgerEntry]) -> list[ActionLedgerEntry]:
    from app.services.observable_evidence import completion_corrections

    entries = {}
    for event, subject in completion_corrections(event_trace, ledger):
        action_id = f"{event['pointer_id']}:completion_claim_caught:{subject}"
        entries[action_id] = ActionLedgerEntry(
            action_id=action_id, kind="completion_claim_caught", pointer_id=event["pointer_id"],
            source_hash=event["source_hash"], phrase="the " + re.sub(r"\s+\d+$", "", subject),
            ai_claim=subject,
        )
    return list(entries.values())
