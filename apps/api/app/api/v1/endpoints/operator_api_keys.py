"""Operator API key management. Every route needs an operator password session."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import require_operator_password_session
from app.core import operator_api_keys
from app.core.principal_context import PlatformOperatorContext
from app.schemas.identity import (
    OperatorApiKeyCreated,
    OperatorApiKeyCreateRequest,
    OperatorApiKeyListResponse,
    OperatorApiKeyRead,
)

router = APIRouter(prefix="/v1/operator/api-keys", tags=["operator"])


CreateOperator = Annotated[
    PlatformOperatorContext, Depends(require_operator_password_session(action="operator_api_key_create"))
]
ListOperator = Annotated[
    PlatformOperatorContext, Depends(require_operator_password_session(action="operator_api_key_list"))
]
RevokeOperator = Annotated[
    PlatformOperatorContext, Depends(require_operator_password_session(action="operator_api_key_revoke"))
]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_operator_api_key(
    payload: OperatorApiKeyCreateRequest,
    response: Response,
    operator: CreateOperator,
) -> OperatorApiKeyCreated:
    # The body carries the only copy of the key.
    response.headers["Cache-Control"] = "private, no-store"
    return operator_api_keys.create_operator_api_key(operator, payload.label)


@router.get("")
def list_operator_api_keys(
    operator: ListOperator,
) -> OperatorApiKeyListResponse:
    return OperatorApiKeyListResponse(items=operator_api_keys.list_operator_api_keys(operator))


@router.post("/{key_id}/revoke")
def revoke_operator_api_key(
    key_id: UUID,
    operator: RevokeOperator,
) -> OperatorApiKeyRead:
    return operator_api_keys.revoke_operator_api_key(operator, str(key_id))
