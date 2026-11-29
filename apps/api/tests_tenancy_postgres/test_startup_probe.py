"""Phase 2A.4 — startup probe rejects misconfigured deployments."""

from __future__ import annotations

import pytest
from sqlalchemy.engine import Engine

from app.core.startup_probe import (
    ProbeResult,
    StartupProbeError,
    run_startup_probe,
)


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]


def test_probe_passes_for_runtime_role(runtime_engine: Engine) -> None:
    """The harness runtime engine has DML grants only — probe must pass."""
    result = run_startup_probe(runtime_engine)
    assert result.skipped is False
    assert result.role_name == "aiw_app_test"
    assert result.is_super is False
    assert result.bypass_rls is False
    assert result.owned_tenant_tables == ()
    assert result.guc_round_trip_ok is True


def test_probe_rejects_owner_role(owner_engine: Engine) -> None:
    """Owner engine = ``aiw`` superuser in the dev container. Phase 2A.5
    rule: never run the API as a superuser, BYPASSRLS, or table-owner role.
    Whichever check fires first, the probe must reject the connection."""
    with pytest.raises(StartupProbeError) as exc:
        run_startup_probe(owner_engine)
    msg = str(exc.value)
    assert any(
        signal in msg
        for signal in ("rolsuper", "rolbypassrls", "owns TENANT_OWNED tables")
    ), f"unexpected probe error message: {msg!r}"


def test_probe_no_ops_on_sqlite() -> None:
    from sqlalchemy import create_engine

    engine = create_engine("sqlite+pysqlite:///:memory:")
    result = run_startup_probe(engine)
    assert result == ProbeResult(skipped=True)
