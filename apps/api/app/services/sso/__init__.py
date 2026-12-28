"""Phase 2B.2 — SSO (OIDC) public API.

Re-exports the small, route-facing surface so endpoints can ``from
app.services import sso`` without dipping into the internal modules.
"""

from __future__ import annotations

from app.services.sso.errors import SSODisabledError
from app.services.sso.oidc import (
    SSOError,
    SSOLoginResult,
    SSOStartState,
    complete_login,
    require_sso_enabled,
    start_login,
)


__all__ = [
    "SSODisabledError",
    "SSOError",
    "SSOLoginResult",
    "SSOStartState",
    "complete_login",
    "require_sso_enabled",
    "start_login",
]
