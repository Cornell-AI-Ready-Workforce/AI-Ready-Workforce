"""Tenant-scoped family reads shared by task-family endpoints."""
from uuid import UUID
from fastapi import HTTPException, status
from app.schemas.task_families import TaskFamily
from app.repositories.runtime import case_repository

def _case_for_task_family(task_family: TaskFamily):
    case_payload = case_repository.get_case(task_family.case_id)
    if case_payload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found for task family")
    return case_payload



def _get_task_family_for_tenant(task_family_id: UUID, tenant_id: str) -> TaskFamily:
    existing = case_repository.get_task_family(task_family_id)
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task family not found")
    case_payload = _case_for_task_family(existing)
    if case_payload.tenant_id != tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task family not found")
    return existing

