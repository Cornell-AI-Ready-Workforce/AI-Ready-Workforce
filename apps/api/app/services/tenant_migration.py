"""Phase 2B.5 follow-on — copy a tenant from shared → isolated_data.

The migration:

1. Validates the destination URL is non-empty.
2. Builds an engine for the destination and runs ``Base.metadata.create_all``
   so the destination has the schema before any rows arrive.
3. Detects an idempotent re-run: if ``tenant_databases`` already has a
   row for this tenant *and* ``tenant_config.isolation_tier`` is
   already ``isolated_data``, drain tier caches before returning
   ``already_migrated=True``.
4. Iterates every TENANT_OWNED model in
   ``app.models.tenancy_classification.MODEL_TENANCY``, selects rows
   where ``tenant_id == <tenant>`` from the shared engine, inserts them
   into the destination engine. Rows whose primary key already exists
   on the destination are skipped (idempotency on partial reruns).
5. Writes the registry row + flips ``tenant_config.isolation_tier``.
6. Audits the migration on the tenant's hash chain.
7. Waits for the tier-cache TTL plus five seconds before reporting success.

Candidate traffic and worker jobs must stop before the copy and stay stopped until this tool reports success.

The shared engine's rows are intentionally NOT deleted in the same step.
The runbook in ``architecture/identity-and-tenancy.md`` describes the post-migration cleanup
once the destination has been verified.

A ``--dry-run=True`` shortcut returns row counts without registering or
flipping the tier — useful as a smoke check before the real flip.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from time import sleep
from typing import Any

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, select

from app.core.security import UserContext
from app.db.base import Base
from app.db.session import SessionLocal, enable_sqlite_foreign_keys
from app.models import entities as _entities  # noqa: F401  (force registration)
from app.models.tenancy_classification import MODEL_TENANCY, TenancyKind
from app.models.instruments import RubricModel
from app.models.identity import MembershipModel
from app.schemas.tenancy import TenantConfigUpdateRequest
from app.repositories.audit import audit
from app.repositories.store import store
from app.db.tenant_config import (
    ISOLATION_TIER_TTL_SECONDS,
)
from app.repositories.tenant_config import (
    get_tenant_config,
)
from app.services.tenant_config import (
    update_tenant_config,
)
from app.services.tenant_export import tenant_row_filter

logger = logging.getLogger(__name__)


def _drain_tier_cache(tenant_id: str) -> None:
    seconds = ISOLATION_TIER_TTL_SECONDS + 5
    logger.info("Waiting %s seconds for tenant %s tier caches to drain; keep candidate traffic and worker jobs stopped", seconds, tenant_id)
    sleep(seconds)


class TenantMigrationError(RuntimeError):
    """Raised on any unrecoverable problem migrating a tenant."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _build_target_engine(connection_url: str):
    """Build a destination engine with SQLite FK enforcement (finding R3-4).

    Every engine in the platform enforces declared FKs on SQLite via
    ``enable_sqlite_foreign_keys``; the migration's destination engines must too,
    or the copy (and any later create) could persist a dangling reference that
    routed connections then trust as FK-enforced data. No-op on Postgres.
    """
    target_engine = create_engine(connection_url, future=True)
    enable_sqlite_foreign_keys(target_engine)
    return target_engine


def _tenant_owned_classes() -> list[type]:
    """Return every TENANT_OWNED ORM class registered with ``Base``.

    Ordered parent-before-child (``Base.metadata.sorted_tables`` is a topological
    sort of FK dependencies) so the per-class copy inserts a table's FK parents
    before the table itself — required now that the destination engine enforces
    FKs (finding R3-4).
    """
    by_class = {
        mapper.class_.__name__: mapper.class_ for mapper in Base.registry.mappers
    }
    tenant_owned = {
        cls_name
        for cls_name, kind in MODEL_TENANCY.items()
        if kind is TenancyKind.TENANT_OWNED
    }
    table_order = {
        table: position for position, table in enumerate(Base.metadata.sorted_tables)
    }
    # WS23 setup-token rows have a tenant-aware FK to shared memberships.
    # Copy the tenant's identity parents before tokens; shared identities remain
    # authoritative and this migration never deletes their source rows.
    out: list[type] = [MembershipModel]
    for cls_name in tenant_owned:
        cls = by_class.get(cls_name)
        if cls is not None:
            out.append(cls)
    out.sort(key=lambda cls: table_order.get(cls.__table__, len(table_order)))
    return out


def _prepare_target_schema(connection_url: str, *, tenant_id: str | None = None) -> None:
    """Apply the schema to the target tenant data plane.

    Postgres targets must use Alembic so isolated data planes receive the
    exact migration history as the shared platform. SQLite remains a
    test/dev shortcut.
    """
    if connection_url.lower().startswith("sqlite"):
        target_engine = _build_target_engine(connection_url)
        try:
            Base.metadata.create_all(target_engine)
        finally:
            target_engine.dispose()
        return

    api_dir = Path(__file__).resolve().parents[2]
    cfg = Config(str(api_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(api_dir / "alembic"))
    cfg.attributes["database_url_override"] = connection_url
    cfg.attributes["migration_tenant_id"] = tenant_id
    command.upgrade(cfg, "head")


def _row_to_dict(row: Any) -> dict[str, Any]:
    """Serialize an ORM row into mapped-attribute → value pairs."""
    return {
        attribute.key: getattr(row, attribute.key)
        for attribute in row.__mapper__.column_attrs
    }


def _existing_pk_set(target_session, model_cls: type) -> set[tuple[Any, ...]]:
    """Return the set of primary-key tuples already present at the destination."""
    pk_cols = list(model_cls.__table__.primary_key.columns)
    if not pk_cols:
        return set()
    rows = target_session.execute(select(*pk_cols)).all()
    if len(pk_cols) == 1:
        return {(row[0],) for row in rows}
    return {tuple(row) for row in rows}


def migrate_tenant_to_isolated(
    user: UserContext,
    *,
    connection_url: str,
    dry_run: bool = False,
) -> dict[str, Any]:
    if not isinstance(connection_url, str) or not connection_url.strip():
        raise TenantMigrationError("connection_url must be a non-empty string")
    tenant_id = user.tenant_id
    if not tenant_id:
        raise TenantMigrationError("user must carry a tenant_id")

    # Idempotent re-run shortcut.
    config = get_tenant_config(tenant_id)
    already_registered = store.tenant_databases.get(tenant_id) is not None
    if (
        not dry_run
        and already_registered
        and config.isolation_tier == "isolated_data"
    ):
        # A prior invocation may have stopped after the flip but before its drain.
        _drain_tier_cache(tenant_id)
        return {
            "tenant_id": tenant_id,
            "dry_run": False,
            "already_migrated": True,
            "tables": {},
        }

    _prepare_target_schema(connection_url, tenant_id=tenant_id)
    target_engine = _build_target_engine(connection_url)

    table_report: dict[str, dict[str, Any]] = {}
    target_factory = None
    if not dry_run:
        from sqlalchemy.orm import sessionmaker

        target_factory = sessionmaker(
            bind=target_engine, autoflush=False, autocommit=False, future=True
        )

    classes = _tenant_owned_classes()
    try:
        with SessionLocal() as src:
            for cls in classes:
                stmt = select(cls).where(tenant_row_filter(src, cls, tenant_id))
                rows = src.execute(stmt).scalars().all()
                count = len(rows)
                table_report[cls.__tablename__] = {"row_count": count}
                if dry_run or count == 0:
                    continue

                assert target_factory is not None
                with target_factory() as dst:
                    existing = _existing_pk_set(dst, cls)
                    inserted = 0
                    pk_cols = list(cls.__table__.primary_key.columns)
                    for row in rows:
                        row_pk = tuple(getattr(row, col.name) for col in pk_cols)
                        if row_pk in existing:
                            continue
                        payload = _row_to_dict(row)
                        if cls is RubricModel:
                            payload["owner_tenant_id"] = tenant_id
                        dst.add(cls(**payload))
                        inserted += 1
                    dst.commit()
                    table_report[cls.__tablename__]["inserted"] = inserted
    finally:
        target_engine.dispose()

    if dry_run:
        return {
            "tenant_id": tenant_id,
            "dry_run": True,
            "tables": table_report,
        }

    # Register destination + flip tier (idempotent).
    now = _now()
    existing_reg = store.tenant_databases.get(tenant_id)
    if existing_reg is None:
        store.tenant_databases[tenant_id] = {
            "tenant_id": tenant_id,
            "connection_url": connection_url,
            "kms_key_id": None,
            "provisioned_at": now,
            "updated_at": now,
        }
    else:
        # Update connection URL if it changed.
        updated = dict(existing_reg)
        updated["connection_url"] = connection_url
        updated["updated_at"] = now
        store.tenant_databases[tenant_id] = updated

    if config.isolation_tier != "isolated_data":
        update_tenant_config(
            user, TenantConfigUpdateRequest(isolation_tier="isolated_data"), tier_change_allowed=True
        )

    audit(
        user,
        action="migrate_to_isolated",
        resource_type="tenant_config",
        resource_id=tenant_id,
        metadata={
            "connection_url_redacted": _redact_url(connection_url),
            "tables": {
                name: {"row_count": data["row_count"]}
                for name, data in table_report.items()
            },
        },
    )

    _drain_tier_cache(tenant_id)
    return {
        "tenant_id": tenant_id,
        "dry_run": False,
        "already_migrated": False,
        "tables": table_report,
    }


def _redact_url(url: str) -> str:
    """Strip any password from a SQLAlchemy URL for audit-safe logging."""
    if "://" not in url:
        return url
    scheme, rest = url.split("://", 1)
    if "@" not in rest:
        return url
    creds, host_path = rest.rsplit("@", 1)
    if ":" not in creds:
        return f"{scheme}://{creds}@{host_path}"
    user, _password = creds.split(":", 1)
    return f"{scheme}://{user}:***@{host_path}"
