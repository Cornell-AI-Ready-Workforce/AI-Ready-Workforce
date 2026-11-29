from __future__ import annotations

from typing import Any


class CandidateWorkspaceApplyError(RuntimeError):
    """A Change Set could not be applied inside its persistence transaction."""


class CandidateWorkspaceToolEffectError(RuntimeError):
    """A tool receipt did not match the effect being completed atomically."""


class CandidateWorkspaceMessageConflictError(RuntimeError):
    """A linked candidate question already has a different answer."""


class CandidateWorkspaceContextError(RuntimeError):
    """A deliberate workspace context reference failed a transaction check."""


class CandidateWorkspaceSaveError(RuntimeError):
    """A candidate direct save failed a transaction-bound contract check."""

    def __init__(
        self,
        code: str,
        *,
        current_revision: dict[str, Any] | None = None,
        deck_error: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.current_revision = current_revision
        self.deck_error = deck_error
