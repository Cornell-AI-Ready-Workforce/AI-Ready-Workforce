from __future__ import annotations

import argparse
import os
import re
import sys
from urllib.parse import quote, urlparse, urlunparse

from sqlalchemy import create_engine, text

from app.core.owner_database_url import owner_database_url


_ROLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def quote_pg_identifier(value: str) -> str:
    if not _ROLE_RE.fullmatch(value):
        raise ValueError("Postgres role name must use letters, digits, and underscores")
    return f'"{value}"'


def quote_pg_literal(value: str) -> str:
    if "\x00" in value:
        raise ValueError("Postgres string literal cannot contain NUL bytes")
    return "'" + value.replace("'", "''") + "'"


def alter_runtime_role_sql(*, role_name: str, password: str) -> str:
    return (
        f"ALTER ROLE {quote_pg_identifier(role_name)} WITH LOGIN PASSWORD "
        f"{quote_pg_literal(password)}"
    )


def runtime_url_from_owner_url(owner_url: str, *, role_name: str, password: str) -> str:
    parsed = urlparse(owner_url)
    if not parsed.scheme or not parsed.hostname:
        raise ValueError("owner_url must be a complete SQLAlchemy/Postgres URL")
    host = parsed.hostname
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    netloc = f"{quote(role_name, safe='')}:{quote(password, safe='')}@{host}"
    if parsed.port is not None:
        netloc = f"{netloc}:{parsed.port}"
    return urlunparse(parsed._replace(netloc=netloc))


def provision_runtime_role(*, owner_url: str, role_name: str, password: str) -> None:
    if not owner_url.strip():
        raise RuntimeError("AIW_DATABASE_OWNER_URL or AIW_DATABASE_URL must be set")
    if not password:
        raise RuntimeError("runtime role password must be set")

    role_ident = quote_pg_identifier(role_name)
    password_literal = quote_pg_literal(password)
    engine = create_engine(owner_url, future=True)
    try:
        with engine.begin() as conn:
            exists = conn.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :role_name"),
                {"role_name": role_name},
            ).first()
            if exists is None:
                conn.execute(
                    text(
                        f"CREATE ROLE {role_ident} WITH LOGIN PASSWORD {password_literal} "
                        "NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOREPLICATION"
                    )
                )
            else:
                # RDS owner roles are not PostgreSQL superusers and cannot
                # restate SUPERUSER or REPLICATION attributes. The runtime
                # role check separately rejects any elevated attributes.
                conn.execute(
                    text(
                        alter_runtime_role_sql(
                            role_name=role_name,
                            password=password,
                        )
                    )
                )

            database_name = str(conn.execute(text("SELECT current_database()")).scalar_one())
            database_ident = quote_pg_identifier(database_name)
            conn.execute(text(f"GRANT CONNECT ON DATABASE {database_ident} TO {role_ident}"))
            conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {role_ident}"))
            conn.execute(
                text(
                    f"GRANT SELECT, INSERT, UPDATE, DELETE "
                    f"ON ALL TABLES IN SCHEMA public TO {role_ident}"
                )
            )
            conn.execute(
                text(
                    f"GRANT USAGE, SELECT "
                    f"ON ALL SEQUENCES IN SCHEMA public TO {role_ident}"
                )
            )
            conn.execute(
                text(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                    f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role_ident}"
                )
            )
            conn.execute(
                text(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                    f"GRANT USAGE, SELECT ON SEQUENCES TO {role_ident}"
                )
            )
            # WS10 A2 capstone: the evidence stream is append-only. Revoke
            # UPDATE/DELETE on event_logs after the blanket grant so a runtime
            # mutation fails with an explicit permission error. Retention only
            # appends (raw_content_purged) and clears bodies in other stores, so
            # the runtime role never needs these privileges here. The baseline
            # omits UPDATE/DELETE RLS policies for append-only events.
            conn.execute(text(f"REVOKE UPDATE, DELETE ON event_logs FROM {role_ident}"))
            conn.execute(
                text(
                    "REVOKE UPDATE, DELETE ON platform_operator_audit_logs "
                    f"FROM {role_ident}"
                )
            )
            # Operator API keys are revoked by UPDATE; rows are never deleted.
            conn.execute(text(f"REVOKE DELETE ON operator_api_keys FROM {role_ident}"))
            conn.execute(
                text(
                    "REVOKE UPDATE, DELETE ON candidate_workspace_artifact_revisions "
                    f"FROM {role_ident}"
                )
            )
            # Scenario bundle revisions are append-only history.
            conn.execute(
                text(f"REVOKE UPDATE, DELETE ON scenario_revisions FROM {role_ident}")
            )
            conn.execute(
                text(
                    "GRANT EXECUTE ON FUNCTION "
                    "purge_candidate_workspace_revision_content(TEXT, TEXT) "
                    f"TO {role_ident}"
                )
            )
    except Exception:
        raise RuntimeError(
            "runtime role provisioning failed; database details suppressed"
        ) from None
    finally:
        engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Provision the non-owner AI-Ready Workforce runtime DB role after migrations."
    )
    parser.add_argument(
        "--owner-url",
        default=owner_database_url() or os.getenv("AIW_DATABASE_URL", ""),
    )
    parser.add_argument("--role-name", default=os.getenv("AIW_RUNTIME_ROLE", "aiw_app"))
    parser.add_argument("--password", default=os.getenv("AIW_RUNTIME_PASSWORD", "aiw_app"))
    parser.add_argument("--print-runtime-url", action="store_true")
    args = parser.parse_args()

    provision_runtime_role(
        owner_url=str(args.owner_url),
        role_name=str(args.role_name),
        password=str(args.password),
    )
    print(f"runtime-role: OK role={args.role_name}")
    if args.print_runtime_url:
        print(runtime_url_from_owner_url(str(args.owner_url), role_name=str(args.role_name), password=str(args.password)))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"runtime-role: FAIL ({exc})", file=sys.stderr)
        raise SystemExit(1)
