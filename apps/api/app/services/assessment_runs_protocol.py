from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import HTTPException, status

from app.schemas.task_families import (
    TaskFamily,
)
from app.repositories.runtime import (
    case_repository,
)
from app.repositories.store import store


def _run_attempt_keys(run_payload: dict[str, Any]) -> list[str]:
    values = run_payload.get("attempt_keys")
    if not isinstance(values, list) or not values:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Assessment run has no configured attempt protocol.",
        )
    return [str(value) for value in values]


def _task_family_for_run(
    run_payload: dict[str, Any],
    *,
    tenant_id: str,
) -> TaskFamily:
    raw_family_id = run_payload.get("task_family_id")
    try:
        family_id = UUID(str(raw_family_id))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Assessment run task family id is invalid.",
        ) from exc
    task_family = case_repository.get_task_family(family_id)
    case = (
        case_repository.get_case(task_family.case_id)
        if task_family is not None
        else None
    )
    if task_family is None or case is None or case.tenant_id != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Assessment run task family is unavailable for this organization.",
        )
    return task_family


def _published_task_family(
    task_family_id: UUID,
    *,
    tenant_id: str,
    db,
) -> TaskFamily:
    family_payload = store.task_families.get_in_session(db, task_family_id, for_update=True)
    case = (
        store.cases.get_in_session(db, UUID(family_payload["case_id"]))
        if family_payload is not None
        else None
    )
    if family_payload is None or case is None or case["tenant_id"] != tenant_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task family not found.",
        )
    task_family = TaskFamily.model_validate(family_payload)
    if task_family.status != "published":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Task family must be published before creating an assessment run; "
                "review and publish this family first."
            ),
        )
    return task_family
