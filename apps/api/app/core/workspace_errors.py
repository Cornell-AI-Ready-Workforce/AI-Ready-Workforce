from __future__ import annotations

from typing import Any


class WorkspaceError(ValueError):
    pass


class WorkspaceConflictError(WorkspaceError):
    def __init__(
        self,
        message: str,
        *,
        current_revision: dict[str, Any] | None = None,
        deck_error: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.current_revision = current_revision
        self.deck_error = deck_error


class WorkspacePermissionError(WorkspaceError):
    pass
