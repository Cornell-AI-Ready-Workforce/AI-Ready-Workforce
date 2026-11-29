"""Keep later tasks on their source session's frozen family."""
from uuid import UUID
from fastapi import HTTPException
from app.repositories.runtime import session_repository


def source_family_id(session_id, tenant_id):
    session = session_repository.get_session(UUID(str(session_id))) if session_id else None
    if session is None or session.tenant_id != tenant_id:
        raise HTTPException(409, 'Task 2 source session is unavailable.')
    return str(session.task_family_id)


def launch_family_id(run, participant, tenant_id):
    if int(participant.get('attempt_index') or 1) > 1:
        family_id = source_family_id(participant.get('source_session_id'), tenant_id)
        if family_id != str(participant['task_family_id']):
            raise HTTPException(409, 'Task 2 source session is unavailable.')
        return UUID(family_id)
    return UUID(str(run['task_family_id']))


def run_content(participant, tenant_id):
    from app.services.assessment_runs_records import _get_run_payload
    from app.repositories.runtime import case_repository

    run = _get_run_payload(UUID(str(participant['run_id'])), tenant_id=tenant_id)
    if run['status'] == 'closed':
        raise HTTPException(409, 'assessment run is closed')
    content = case_repository.get_family_content(launch_family_id(run, participant, tenant_id), tenant_id=tenant_id)
    if content is None:
        raise HTTPException(409, 'Assessment run task family is unavailable for this organization.')
    return run, content
