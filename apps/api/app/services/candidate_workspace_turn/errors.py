from __future__ import annotations


class CandidateWorkspaceAssistantTurnError(ValueError):
    pass


class _RecordedCandidateWorkspaceAssistantTurnError(
    CandidateWorkspaceAssistantTurnError
):
    """The terminal failure event was already persisted with tool linkage."""


class _AssistantTurnCancelled(Exception):
    pass


class _AssistantTurnAlreadyCancelled(Exception):
    pass


class _AssistantTurnAlreadyFinished(Exception):
    pass
