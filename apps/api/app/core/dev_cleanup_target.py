"""Database targets used by the local demo, QA stack and pytest workers."""

import os
import re

from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


def require_local_cleanup_target(runtime: str | URL, owner: str | None) -> None:
    def target(value: str | URL) -> tuple[str, int, str]:
        try:
            url = make_url(value)
        except (ArgumentError, ValueError):
            raise ValueError("Invalid cleanup database URL") from None
        port, name = url.port, url.database or ""
        if (
            url.drivername == "postgresql+psycopg"
            and url.host in {"localhost", "127.0.0.1", "::1"}
            and not url.query
            and not os.getenv("PGHOSTADDR")
            and not os.getenv("PGSERVICE")
            and port is not None
            and (
                (port, name) in {(5433, "aiw_demo"), (55433, "aiw")}
                or re.fullmatch(r"aiw_test_(main|gw\d+|tenancy)_\d+_[0-9a-f]{8}", name)
            )
        ):
            return url.host, port, name
        raise ValueError("Cleanup requires a known local demo, QA or test database")

    runtime_target = target(runtime)
    if owner and target(owner) != runtime_target:
        raise ValueError("Cleanup requires AIW_DATABASE_URL and AIW_DATABASE_OWNER_URL to target the same database")
