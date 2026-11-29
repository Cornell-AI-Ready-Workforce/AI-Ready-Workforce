RECORDS = {
    "artifacts": "CandidateWorkspaceArtifactModel",
    "artifact_revisions": "CandidateWorkspaceArtifactRevisionModel",
    "workspace_messages": "CandidateWorkspaceMessageModel",
    "workspace_context_items": "CandidateWorkspaceContextItemModel",
    "staged_outputs": "CandidateWorkspaceStagedOutputModel",
    "changesets": "CandidateWorkspaceChangeSetModel",
    "workspace_tool_invocations": "CandidateWorkspaceToolInvocationModel",
    "events": "EventLogModel",
}


def models_by_name():
    import app.models  # noqa: F401 - register the loaded checkout's mapped classes
    from app.db.base import Base

    return {mapper.class_.__name__: mapper.class_ for mapper in Base.registry.mappers}
