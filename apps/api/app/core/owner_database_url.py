"""Owner database URL with an optional, separately injected password.

AWS owner one-shot tasks receive a password-free ``AIW_DATABASE_OWNER_URL``
and the RDS-managed master password as ``AIW_DATABASE_OWNER_PASSWORD``. ECS
resolves the password at task start, so each new task gets the current value
after a rotation. Local stacks keep a plain ``AIW_DATABASE_OWNER_URL``.
Error messages never include the URL or a password.
"""

from __future__ import annotations

from collections.abc import Mapping
import os
from urllib.parse import quote, urlsplit, urlunsplit


class OwnerDatabaseUrlError(RuntimeError):
    """The owner URL and the injected password cannot be merged.

    A RuntimeError, not a ValueError: pydantic wraps a ValueError raised during
    Settings validation and echoes the inputs, including both passwords.
    """


def with_owner_password(owner_url: str | None, password: str | None) -> str | None:
    if not password:
        return owner_url
    if not owner_url:
        raise OwnerDatabaseUrlError(
            "AIW_DATABASE_OWNER_PASSWORD is set without AIW_DATABASE_OWNER_URL"
        )
    if "#" in owner_url:
        # urllib ends the URL at "#"; SQLAlchemy and libpq read a password after it.
        raise OwnerDatabaseUrlError('AIW_DATABASE_OWNER_URL must not contain "#"')
    try:
        parts = urlsplit(owner_url)
    except ValueError:
        parts = None
    if parts is None:
        # Raised outside the except block: no chained ValueError can carry the URL.
        raise OwnerDatabaseUrlError("AIW_DATABASE_OWNER_URL is not a valid URL")
    userinfo, separator, host = parts.netloc.rpartition("@")
    if not separator or not userinfo:
        raise OwnerDatabaseUrlError(
            "AIW_DATABASE_OWNER_URL must name a user when AIW_DATABASE_OWNER_PASSWORD is set"
        )
    if ":" in userinfo:
        raise OwnerDatabaseUrlError(
            "AIW_DATABASE_OWNER_URL already carries a password; "
            "remove it or unset AIW_DATABASE_OWNER_PASSWORD"
        )
    netloc = f"{userinfo}:{quote(password, safe='')}@{host}"
    return urlunsplit(parts._replace(netloc=netloc))


def owner_database_url(environ: Mapping[str, str] = os.environ) -> str | None:
    return with_owner_password(
        environ.get("AIW_DATABASE_OWNER_URL"),
        environ.get("AIW_DATABASE_OWNER_PASSWORD"),
    )
