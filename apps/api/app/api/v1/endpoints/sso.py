"""OIDC SSO endpoints (Phase 2B.2).

* ``GET /v1/auth/sso/{tenant_id}/start?next=...`` — issues PKCE + state,
  302-redirects the browser to the IdP.
* ``GET /v1/auth/sso/{tenant_id}/callback?code=&state=`` — atomically
  consumes the state row, exchanges the authorization code for an ID
  token, auto-provisions the user when the tenant config allows it, and
  returns a AI-Ready Workforce session JWT in the response body.

Both routes answer 403 while ``AIW_SSO_ENABLED`` is off, which is the default.

Returning the JWT in the body (rather than redirecting with a fragment)
keeps the integration simple for the frontend — the SSO callback page on
``apps/app`` posts the JSON to its own session-storage handler.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import RedirectResponse

from app.core.rate_limit import (
    RATE_LIMIT_WINDOW_SECONDS,
    SSO_START_RATE_LIMIT,
    rate_limit,
)
from app.services import sso as sso_service


def _refuse_while_disabled() -> None:
    try:
        sso_service.require_sso_enabled()
    except sso_service.SSODisabledError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc


# A router dependency runs before the rate limit and the parameter checks.
router = APIRouter(
    prefix="/v1/auth/sso", tags=["sso"], dependencies=[Depends(_refuse_while_disabled)]
)


@router.get(
    "/{tenant_id}/start",
    dependencies=[
        Depends(
            rate_limit(
                "sso_start",
                limit=SSO_START_RATE_LIMIT,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def start_sso(
    tenant_id: str,
    next: str = Query("/dashboard", min_length=1, max_length=512),
) -> RedirectResponse:
    try:
        state = sso_service.start_login(
            tenant_id=tenant_id, redirect_after_path=next
        )
    except sso_service.SSOError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return RedirectResponse(url=state.authorize_url, status_code=302)


@router.get("/{tenant_id}/callback")
def callback_sso(
    tenant_id: str,
    code: str = Query(..., min_length=1, max_length=2048),
    state: str = Query(..., min_length=1, max_length=128),
) -> dict:
    try:
        result = sso_service.complete_login(
            jti=state, code=code, tenant_id=tenant_id
        )
    except sso_service.SSOError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return {
        "access_token": result.access_token,
        "token_type": "bearer",
        "expires_at": result.expires_at.isoformat(),
        "user_id": result.user_id,
        "organization_id": result.organization_id,
        "tenant_id": result.organization_id,
        "org_slug": result.org_slug,
        "role": result.role,
        "email": result.email,
        "redirect_after_path": result.redirect_after_path,
    }
