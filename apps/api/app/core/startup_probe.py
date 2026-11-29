"""Phase 2A.4 — production runtime role startup probe.

Belt-and-suspenders. The API issues this probe once on lifespan startup;
refuses to serve traffic when the deployment is misconfigured.

Checks (Postgres only — SQLite skips):

1. ``rolsuper = false`` on the connecting role.
2. ``rolbypassrls = false`` on the connecting role.
3. The connecting role does NOT own any TENANT_OWNED table — owners
   bypass RLS unless FORCE is set, and the runtime role should never
   need DDL.
4. ``set_config('app.current_tenant_id', 'probe', true)`` round-trips
   to ``current_setting('app.current_tenant_id', true)`` — proves the
   GUC machinery is reachable.

Optional add-ons (provider-specific, run only if the probe is given an
``optional_role_membership_check`` — e.g. AWS RDS ``rds_superuser``).
The portable checks above are always the gate.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.models.tenancy_classification import MODEL_TENANCY, TenancyKind


class StartupProbeError(RuntimeError):
    """Raised when the runtime role / GUC probe rejects the deployment."""


@dataclass(frozen=True)
class ProbeResult:
    skipped: bool
    role_name: str | None = None
    is_super: bool | None = None
    bypass_rls: bool | None = None
    owned_tenant_tables: tuple[str, ...] = ()
    guc_round_trip_ok: bool | None = None


def _tenant_owned_table_names() -> list[str]:
    from app.db.base import Base
    from app.models import entities  # noqa: F401  — force registration

    by_name = {mapper.class_.__name__: mapper.class_ for mapper in Base.registry.mappers}
    out: list[str] = []
    for cls_name, kind in MODEL_TENANCY.items():
        if kind is not TenancyKind.TENANT_OWNED:
            continue
        cls = by_name.get(cls_name)
        if cls is None:
            continue
        out.append(cls.__tablename__)
    return out


def run_startup_probe(engine: Engine, *, optional_role_membership_checks: Iterable[str] = ()) -> ProbeResult:
    """Execute the probe against ``engine`` and raise StartupProbeError on failure.

    ``optional_role_membership_checks`` is an iterable of role names
    (e.g. "rds_superuser") that the runtime role MUST NOT belong to.
    Provider-specific; defaults to no extra checks.
    """
    if engine.dialect.name != "postgresql":
        return ProbeResult(skipped=True)

    tenant_tables = _tenant_owned_table_names()

    with engine.connect() as conn:
        role_row = conn.execute(
            text(
                "SELECT session_user, rolsuper, rolbypassrls "
                "FROM pg_roles WHERE rolname = session_user"
            )
        ).first()
        if role_row is None:  # pragma: no cover — should never happen
            raise StartupProbeError("current_user not found in pg_roles")

        role_name = str(role_row[0])
        is_super = bool(role_row[1])
        bypass_rls = bool(role_row[2])
        if is_super:
            raise StartupProbeError(
                f"runtime role {role_name!r} has rolsuper=true — must be a non-superuser role"
            )
        if bypass_rls:
            raise StartupProbeError(
                f"runtime role {role_name!r} has rolbypassrls=true — must not bypass RLS"
            )

        owned = []
        if tenant_tables:
            rows = conn.execute(
                text(
                    """
                    SELECT c.relname
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public'
                      AND c.relname = ANY(:names)
                      AND c.relowner = (SELECT oid FROM pg_roles WHERE rolname = current_user)
                    """
                ),
                {"names": tenant_tables},
            ).all()
            owned = [str(r[0]) for r in rows]
        if owned:
            raise StartupProbeError(
                f"runtime role {role_name!r} owns TENANT_OWNED tables {owned!r} — "
                "must not be the table owner. Migrations should run under AIW_DATABASE_OWNER_URL "
                "and the API should run under AIW_DATABASE_URL with separate roles."
            )

        for forbidden_role in optional_role_membership_checks:
            membership = conn.execute(
                text("SELECT pg_has_role(current_user, :role, 'MEMBER')"),
                {"role": forbidden_role},
            ).scalar()
            if bool(membership):
                raise StartupProbeError(
                    f"runtime role {role_name!r} is a member of {forbidden_role!r}; refuse to serve"
                )

        # GUC round-trip — issue inside the implicit autobegin transaction
        # SQLAlchemy 2.x opens on first execute(). set_config(..., true) is
        # transaction-scoped; the autobegin transaction is the right scope.
        conn.execute(text("SELECT set_config('app.current_tenant_id', 'probe', true)"))
        value = conn.execute(text("SELECT current_setting('app.current_tenant_id', true)")).scalar()
        guc_ok = value == "probe"
        if not guc_ok:
            raise StartupProbeError(
                f"GUC round-trip failed: set_config returned {value!r} (expected 'probe')"
            )

    return ProbeResult(
        skipped=False,
        role_name=role_name,
        is_super=is_super,
        bypass_rls=bypass_rls,
        owned_tenant_tables=tuple(owned),
        guc_round_trip_ok=guc_ok,
    )
