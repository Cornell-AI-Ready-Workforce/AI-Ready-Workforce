"""The committed action text passed to the shared operator ledger."""

from dataclasses import dataclass


@dataclass
class ScoreVersionAudit:
    action: str | None = None
