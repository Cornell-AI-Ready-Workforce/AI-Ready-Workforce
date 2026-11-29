from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from urllib.parse import unquote, urlparse

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.core.owner_database_url import owner_database_url


class RuntimeRoleCheckError(RuntimeError):
    """Raised when the configured runtime role is unsafe or unreachable."""


@dataclass(frozen=True)
class RuntimeRoleConfig:
    owner_url: str
    runtime_url: str
    owner_user: str
    runtime_user: str


@dataclass(frozen=True)
class OwnerIdentity:
    current_user: str
    database_name: str


@dataclass(frozen=True)
class RuntimeRoleFacts:
    current_user: str
    database_name: str
    is_superuser: bool
    can_bypass_rls: bool
    can_create_database: bool
    can_create_role: bool
    can_replicate: bool
    owns_public_objects: int
    can_create_public_schema: bool
    has_organizations_table: bool
    can_select_organizations: bool
    can_insert_organizations: bool
    can_update_organizations: bool
    can_delete_organizations: bool


def _assert_postgres_url(value: str, *, env_name: str) -> str:
    normalized = (value or "").strip()
    if not normalized:
        raise RuntimeRoleCheckError(f"{env_name} must be set")

    lowered = normalized.lower()
    if lowered.startswith("sqlite"):
        raise RuntimeRoleCheckError(f"{env_name} must be a Postgres URL, not SQLite")
    if not (
        lowered.startswith("postgresql://")
        or lowered.startswith("postgresql+")
        or lowered.startswith("postgres://")
    ):
        raise RuntimeRoleCheckError(f"{env_name} must be a postgresql:// or postgresql+psycopg:// URL")
    return normalized


def _url_user(value: str, *, env_name: str) -> str:
    parsed = urlparse(value)
    if not parsed.hostname:
        raise RuntimeRoleCheckError(f"{env_name} must include a host")
    if not parsed.username:
        raise RuntimeRoleCheckError(f"{env_name} must include a Postgres user")
    return unquote(parsed.username)


def validate_runtime_role_config(*, owner_url: str, runtime_url: str) -> RuntimeRoleConfig:
    owner = _assert_postgres_url(owner_url, env_name="AIW_DATABASE_OWNER_URL")
    runtime = _assert_postgres_url(runtime_url, env_name="AIW_DATABASE_URL")
    owner_user = _url_user(owner, env_name="AIW_DATABASE_OWNER_URL")
    runtime_user = _url_user(runtime, env_name="AIW_DATABASE_URL")
    if owner_user == runtime_user:
        raise RuntimeRoleCheckError(
            "AIW_DATABASE_OWNER_URL and AIW_DATABASE_URL must use different Postgres users"
        )
    return RuntimeRoleConfig(
        owner_url=owner,
        runtime_url=runtime,
        owner_user=owner_user,
        runtime_user=runtime_user,
    )


def _create_engine(url: str) -> Engine:
    return create_engine(url, future=True, pool_pre_ping=True)


def fetch_owner_identity(owner_url: str) -> OwnerIdentity:
    engine = _create_engine(owner_url)
    try:
        with engine.connect() as conn:
            row = conn.execute(
                text("SELECT current_user AS current_user, current_database() AS database_name")
            ).one()
    except Exception as exc:  # pragma: no cover - exercised against live Postgres
        raise RuntimeRoleCheckError(f"owner URL connection failed: {exc}") from exc
    finally:
        engine.dispose()

    mapping = row._mapping
    return OwnerIdentity(
        current_user=str(mapping["current_user"]),
        database_name=str(mapping["database_name"]),
    )


def fetch_runtime_role_facts(runtime_url: str) -> RuntimeRoleFacts:
    engine = _create_engine(runtime_url)
    try:
        with engine.connect() as conn:
            role_row = conn.execute(
                text(
                    """
                    SELECT
                        current_user AS current_user,
                        current_database() AS database_name,
                        r.rolsuper AS is_superuser,
                        r.rolbypassrls AS can_bypass_rls,
                        r.rolcreatedb AS can_create_database,
                        r.rolcreaterole AS can_create_role,
                        r.rolreplication AS can_replicate
                    FROM pg_roles r
                    WHERE r.rolname = current_user
                    """
                )
            ).one()
            owns_public_objects = conn.execute(
                text(
                    """
                    SELECT count(*)
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public'
                      AND c.relkind IN ('r', 'p', 'v', 'm', 'S')
                      AND pg_get_userbyid(c.relowner) = current_user
                    """
                )
            ).scalar_one()
            can_create_public_schema = conn.execute(
                text("SELECT has_schema_privilege(current_user, 'public', 'CREATE')")
            ).scalar_one()
            has_organizations_table = bool(
                conn.execute(text("SELECT to_regclass('public.organizations') IS NOT NULL")).scalar_one()
            )
            dml = {
                "can_select_organizations": False,
                "can_insert_organizations": False,
                "can_update_organizations": False,
                "can_delete_organizations": False,
            }
            if has_organizations_table:
                dml_row = conn.execute(
                    text(
                        """
                        SELECT
                            has_table_privilege(current_user, 'public.organizations', 'SELECT')
                                AS can_select_organizations,
                            has_table_privilege(current_user, 'public.organizations', 'INSERT')
                                AS can_insert_organizations,
                            has_table_privilege(current_user, 'public.organizations', 'UPDATE')
                                AS can_update_organizations,
                            has_table_privilege(current_user, 'public.organizations', 'DELETE')
                                AS can_delete_organizations
                        """
                    )
                ).one()
                dml = dict(dml_row._mapping)
    except Exception as exc:  # pragma: no cover - exercised against live Postgres
        raise RuntimeRoleCheckError(
            "runtime URL connection failed; run `make provision-runtime-role` "
            "after confirming AIW_DATABASE_OWNER_URL and AIW_RUNTIME_PASSWORD "
            f"({exc})"
        ) from exc
    finally:
        engine.dispose()

    mapping = role_row._mapping
    return RuntimeRoleFacts(
        current_user=str(mapping["current_user"]),
        database_name=str(mapping["database_name"]),
        is_superuser=bool(mapping["is_superuser"]),
        can_bypass_rls=bool(mapping["can_bypass_rls"]),
        can_create_database=bool(mapping["can_create_database"]),
        can_create_role=bool(mapping["can_create_role"]),
        can_replicate=bool(mapping["can_replicate"]),
        owns_public_objects=int(owns_public_objects),
        can_create_public_schema=bool(can_create_public_schema),
        has_organizations_table=has_organizations_table,
        can_select_organizations=bool(dml["can_select_organizations"]),
        can_insert_organizations=bool(dml["can_insert_organizations"]),
        can_update_organizations=bool(dml["can_update_organizations"]),
        can_delete_organizations=bool(dml["can_delete_organizations"]),
    )


def validate_runtime_role_health(
    *,
    config: RuntimeRoleConfig,
    owner: OwnerIdentity,
    runtime: RuntimeRoleFacts,
) -> None:
    failures: list[str] = []
    if owner.current_user != config.owner_user:
        failures.append(
            f"owner URL authenticated as {owner.current_user!r}, expected {config.owner_user!r}"
        )
    if owner.database_name != runtime.database_name:
        failures.append(
            f"owner/runtime URLs point at different databases: {owner.database_name!r} vs {runtime.database_name!r}"
        )
    try:
        validate_runtime_only_health(
            runtime=runtime,
            expected_runtime_role=config.runtime_user,
        )
    except RuntimeRoleCheckError as exc:
        failures.append(str(exc).split(". Run `", 1)[0])

    if failures:
        detail = "; ".join(failures)
        raise RuntimeRoleCheckError(
            f"{detail}. Run `make provision-runtime-role` after migrations and confirm "
            "AIW_DATABASE_OWNER_URL, AIW_DATABASE_URL, AIW_RUNTIME_ROLE, and AIW_RUNTIME_PASSWORD."
        )


def validate_runtime_only_health(
    *,
    runtime: RuntimeRoleFacts,
    expected_runtime_role: str,
) -> None:
    expected = expected_runtime_role.strip()
    if not expected:
        raise RuntimeRoleCheckError("AIW_RUNTIME_ROLE must be set")

    failures: list[str] = []
    if runtime.current_user != expected:
        failures.append(
            f"runtime URL authenticated as {runtime.current_user!r}; "
            f"expected runtime role {expected}"
        )
    if runtime.is_superuser:
        failures.append("runtime role must not be SUPERUSER")
    if runtime.can_bypass_rls:
        failures.append("runtime role must not have BYPASSRLS")
    if runtime.can_create_database:
        failures.append("runtime role must not have CREATEDB")
    if runtime.can_create_role:
        failures.append("runtime role must not have CREATEROLE")
    if runtime.can_replicate:
        failures.append("runtime role must not have REPLICATION")
    if runtime.owns_public_objects:
        failures.append("runtime role must not own public schema objects")
    if runtime.can_create_public_schema:
        failures.append("runtime role must not have CREATE on schema public")
    if not runtime.has_organizations_table:
        failures.append("public.organizations table is missing; run migrations before checking runtime role")

    dml_grants = (
        runtime.can_select_organizations,
        runtime.can_insert_organizations,
        runtime.can_update_organizations,
        runtime.can_delete_organizations,
    )
    if runtime.has_organizations_table and not all(dml_grants):
        failures.append("runtime role is missing DML grants on public.organizations")

    if failures:
        detail = "; ".join(failures)
        raise RuntimeRoleCheckError(
            f"{detail}. Run the runtime-role provisioning one-shot after migrations "
            "and verify the runtime database secret."
        )


def check_runtime_role(*, owner_url: str, runtime_url: str) -> RuntimeRoleFacts:
    config = validate_runtime_role_config(owner_url=owner_url, runtime_url=runtime_url)
    owner = fetch_owner_identity(config.owner_url)
    runtime = fetch_runtime_role_facts(config.runtime_url)
    validate_runtime_role_health(config=config, owner=owner, runtime=runtime)
    return runtime


def check_runtime_role_runtime_only(
    *,
    runtime_url: str,
    expected_runtime_role: str,
) -> RuntimeRoleFacts:
    runtime = _assert_postgres_url(runtime_url, env_name="AIW_DATABASE_URL")
    configured_user = _url_user(runtime, env_name="AIW_DATABASE_URL")
    expected = expected_runtime_role.strip()
    if configured_user != expected:
        raise RuntimeRoleCheckError(
            f"AIW_DATABASE_URL user {configured_user!r} does not match "
            f"AIW_RUNTIME_ROLE {expected!r}"
        )
    facts = fetch_runtime_role_facts(runtime)
    validate_runtime_only_health(
        runtime=facts,
        expected_runtime_role=expected,
    )
    return facts


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check AI-Ready Workforce Postgres owner/runtime role separation."
    )
    parser.add_argument("--owner-url", default=owner_database_url() or "")
    parser.add_argument("--runtime-url", default=os.getenv("AIW_DATABASE_URL", ""))
    parser.add_argument(
        "--runtime-only",
        action="store_true",
        help="Validate only the runtime credential; intended for the ECS one-shot check.",
    )
    parser.add_argument(
        "--expected-runtime-role",
        default=os.getenv("AIW_RUNTIME_ROLE", "aiw_app"),
    )
    args = parser.parse_args()

    if args.runtime_only:
        facts = check_runtime_role_runtime_only(
            runtime_url=str(args.runtime_url),
            expected_runtime_role=str(args.expected_runtime_role),
        )
    else:
        facts = check_runtime_role(
            owner_url=str(args.owner_url),
            runtime_url=str(args.runtime_url),
        )
    print(
        "runtime-role-check: OK "
        f"runtime={facts.current_user} database={facts.database_name} "
        "privileged=false ddl=false"
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"runtime-role-check: FAIL ({exc})", file=sys.stderr)
        raise SystemExit(1)
