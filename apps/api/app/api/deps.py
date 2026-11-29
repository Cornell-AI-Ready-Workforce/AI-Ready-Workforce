from fastapi import Depends, HTTPException, Request, status
from pydantic import BaseModel

from app.core.principal_context import PlatformOperatorContext
from app.core.security import (
    UserContext,
    get_platform_operator_context,
    get_user_context,
)


class RequestContext(BaseModel):
    request_id: str | None = None


def request_context(request: Request) -> RequestContext:
    return RequestContext(request_id=request.headers.get("x-request-id"))


def require_roles(*allowed_roles: str):
    allowed_set = set(allowed_roles)

    def checker(user: UserContext = Depends(get_user_context)) -> UserContext:
        if user.role not in allowed_set:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")
        return user

    return checker


def require_platform_operator(*, action: str, target_tenant_id: str | None = None):
    def checker(
        operator: PlatformOperatorContext = Depends(
            get_platform_operator_context
        ),
    ) -> PlatformOperatorContext:
        from app.db.platform_operator_audit import (
            append_platform_operator_audit,
        )

        append_platform_operator_audit(
            actor_subject=operator.subject,
            action=action,
            outcome="success",
            target_tenant_id=target_tenant_id,
        )
        return operator

    return checker


PASSWORD_SESSION_REQUIRED = (
    "This operation needs an operator password session; an operator API key cannot run it"
)


def require_operator_password_session(*, action: str):
    """Refuse operator API keys on routes that manage keys or issue credentials."""

    def checker(
        operator: PlatformOperatorContext = Depends(
            get_platform_operator_context
        ),
    ) -> PlatformOperatorContext:
        if operator.api_key_id is None:
            return operator
        from app.db.platform_operator_audit import (
            append_platform_operator_audit,
        )

        append_platform_operator_audit(
            actor_subject=operator.subject,
            action=action,
            outcome="denied",
            api_key_id=operator.api_key_id,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=PASSWORD_SESSION_REQUIRED,
        )

    return checker
