"""The OIDC client secret of a tenant, from its Secrets Manager reference or its literal value."""

from __future__ import annotations

import logging
import re
from typing import Any

from app.core import secrets
from app.core.config import get_settings
from app.services.sso.errors import SSOError

logger = logging.getLogger("aiw.sso")


def resolve_client_secret(sso_config: dict[str, Any], tenant_id: str) -> str:
    if "client_secret_ref" not in sso_config:
        return sso_config.get("client_secret") or ""

    # Tenant admins also control the endpoint that receives this secret.
    ref = sso_config["client_secret_ref"]
    match = re.fullmatch(
        r"aiw/sso/([A-Za-z0-9_+=.@-]+)/[A-Za-z0-9_+=.@-]+",
        ref if isinstance(ref, str) else "",
    )
    if not match or match[1] != tenant_id or ".." in ref:
        raise SSOError("invalid tenant SSO client secret reference")
    if not get_settings().managed_secrets_enabled:
        raise SSOError("SSO client secret references require managed secrets")
    try:
        return secrets.fetch_secret_string(ref)
    except Exception as exc:
        logger.error("sso_client_secret_fetch_failed error_class=%s", type(exc).__name__)
        raise SSOError("could not resolve SSO client secret in Secrets Manager") from None
