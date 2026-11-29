from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.intake import (
    BusinessContextPack,
    GeneratorConversation,
    GeneratorConversationTurnCreate,
)
from app.services.generator_conversation import (
    GeneratorConversationConflictError,
    GeneratorConversationIdempotencyConflictError,
    GeneratorConversationNotFoundError,
    append_turn,
    create_conversation,
    get_conversation,
    list_conversations,
    summarize_conversation,
)

router = APIRouter(
    prefix="/v1/generator-conversations",
    tags=["generator-conversations"],
)
GENERATOR_ROLES = ("admin", "hiring_manager", "hiring_specialist")


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail="Not Found",
    )


@router.post(
    "",
    response_model=GeneratorConversation,
    status_code=status.HTTP_201_CREATED,
)
def create_generator_conversation(
    user: UserContext = Depends(require_roles(*GENERATOR_ROLES)),
) -> GeneratorConversation:
    return create_conversation(
        tenant_id=user.tenant_id,
        created_by=user.user_id,
    )


@router.get("", response_model=dict[str, list[GeneratorConversation]])
def list_generator_conversations(
    user: UserContext = Depends(require_roles(*GENERATOR_ROLES)),
) -> dict[str, list[GeneratorConversation]]:
    return {"items": list_conversations(tenant_id=user.tenant_id)}


@router.get("/{conversation_id}", response_model=GeneratorConversation)
def get_generator_conversation(
    conversation_id: UUID,
    user: UserContext = Depends(require_roles(*GENERATOR_ROLES)),
) -> GeneratorConversation:
    conversation = get_conversation(
        tenant_id=user.tenant_id,
        conversation_id=conversation_id,
    )
    if conversation is None:
        raise _not_found()
    return conversation


@router.post(
    "/{conversation_id}/turns",
    response_model=GeneratorConversation,
    status_code=status.HTTP_201_CREATED,
)
def append_generator_conversation_turn(
    conversation_id: UUID,
    payload: GeneratorConversationTurnCreate,
    user: UserContext = Depends(require_roles(*GENERATOR_ROLES)),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
    ),
) -> GeneratorConversation:
    if idempotency_key is None or not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing Idempotency-Key header",
        )
    try:
        return append_turn(
            tenant_id=user.tenant_id,
            conversation_id=conversation_id,
            payload=payload,
            idempotency_key=idempotency_key,
        )
    except GeneratorConversationNotFoundError as exc:
        raise _not_found() from exc
    except GeneratorConversationIdempotencyConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except GeneratorConversationConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc


@router.post(
    "/{conversation_id}/summarize",
    response_model=BusinessContextPack,
    status_code=status.HTTP_201_CREATED,
)
def summarize_generator_conversation(
    conversation_id: UUID,
    user: UserContext = Depends(require_roles(*GENERATOR_ROLES)),
) -> BusinessContextPack:
    try:
        return summarize_conversation(
            user=user,
            conversation_id=conversation_id,
        )
    except GeneratorConversationNotFoundError as exc:
        raise _not_found() from exc
    except GeneratorConversationConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
