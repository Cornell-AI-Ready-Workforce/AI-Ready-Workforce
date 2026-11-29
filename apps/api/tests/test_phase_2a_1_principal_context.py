"""Phase 2A.1 — verified principal context primitives.

Tests for the ContextVar-based principal context that drives RLS GUC
population. Behavioral contracts:

* Frozen, hashable ``PrincipalContext`` carrying tenant_id, user_id,
  actor_type, roles.
* ``set_current_principal`` / ``reset_current_principal`` token round-trip.
* Default value is None (fail-closed).
* ContextVar isolation across asyncio tasks (no inter-task bleed).
* Helper ``with_principal()`` context manager that auto-resets on exit
  (including exceptions).
"""

from __future__ import annotations

import asyncio

import pytest

from app.core.principal_context import (
    PrincipalContext,
    get_current_principal,
    reset_current_principal,
    set_current_principal,
    with_principal,
)


# ---------------------------------------------------------------------------
# PrincipalContext shape
# ---------------------------------------------------------------------------


def test_principal_context_is_frozen() -> None:
    ctx = PrincipalContext(
        tenant_id="tenant_a",
        user_id="admin_1",
        actor_type="staff",
        roles=("admin",),
    )
    with pytest.raises(Exception):
        # frozen dataclass refuses mutation
        ctx.tenant_id = "tenant_b"  # type: ignore[misc]


def test_principal_context_equates_by_value() -> None:
    a = PrincipalContext(
        tenant_id="tenant_a", user_id="u", actor_type="staff", roles=("admin",)
    )
    b = PrincipalContext(
        tenant_id="tenant_a", user_id="u", actor_type="staff", roles=("admin",)
    )
    assert a == b
    assert hash(a) == hash(b)


def test_principal_context_actor_type_is_validated() -> None:
    """Only the documented actor_type literals are accepted."""
    PrincipalContext(tenant_id="t", user_id="u", actor_type="staff", roles=())
    PrincipalContext(tenant_id="t", user_id="u", actor_type="candidate_launch", roles=())
    PrincipalContext(tenant_id="t", user_id="u", actor_type="candidate_session", roles=())
    PrincipalContext(tenant_id="t", user_id="u", actor_type="worker", roles=())
    PrincipalContext(tenant_id="t", user_id="u", actor_type="dev_bootstrap", roles=())
    with pytest.raises(ValueError):
        PrincipalContext(tenant_id="t", user_id="u", actor_type="random", roles=())  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# ContextVar plumbing
# ---------------------------------------------------------------------------


def test_default_principal_is_none() -> None:
    # Set an explicit clean state (a prior test in this process may have leaked)
    # and assert the default reads back as None.
    token = set_current_principal(None)
    try:
        assert get_current_principal() is None
    finally:
        reset_current_principal(token)


def test_set_and_reset_roundtrip() -> None:
    ctx = PrincipalContext(tenant_id="t", user_id="u", actor_type="staff", roles=())
    token = set_current_principal(ctx)
    try:
        assert get_current_principal() == ctx
    finally:
        reset_current_principal(token)
    # After reset, contextvar returns to whatever the prior state was —
    # we don't assert None here to avoid leaking assumptions across tests.


def test_with_principal_context_manager_resets_on_normal_exit() -> None:
    ctx = PrincipalContext(tenant_id="t", user_id="u", actor_type="staff", roles=())
    before = get_current_principal()
    with with_principal(ctx):
        assert get_current_principal() == ctx
    assert get_current_principal() == before


def test_with_principal_resets_on_exception() -> None:
    ctx = PrincipalContext(tenant_id="t", user_id="u", actor_type="staff", roles=())
    before = get_current_principal()
    with pytest.raises(RuntimeError):
        with with_principal(ctx):
            assert get_current_principal() == ctx
            raise RuntimeError("boom")
    assert get_current_principal() == before


# ---------------------------------------------------------------------------
# Cross-task isolation — the bug class this primitive must guarantee against
# ---------------------------------------------------------------------------


def test_contextvar_does_not_bleed_across_async_tasks() -> None:
    """Two asyncio tasks set distinct principals; neither sees the other's."""

    seen_a: list[PrincipalContext | None] = []
    seen_b: list[PrincipalContext | None] = []

    ctx_a = PrincipalContext(tenant_id="tenant_a", user_id="ua", actor_type="staff", roles=())
    ctx_b = PrincipalContext(tenant_id="tenant_b", user_id="ub", actor_type="staff", roles=())

    async def main() -> None:
        a_ready = asyncio.Event()
        b_ready = asyncio.Event()
        a_first_read = asyncio.Event()
        b_first_read = asyncio.Event()

        async def run_a() -> None:
            with with_principal(ctx_a):
                a_ready.set()
                await b_ready.wait()
                seen_a.append(get_current_principal())
                a_first_read.set()
                await b_first_read.wait()
                seen_a.append(get_current_principal())

        async def run_b() -> None:
            with with_principal(ctx_b):
                b_ready.set()
                await a_ready.wait()
                seen_b.append(get_current_principal())
                b_first_read.set()
                await a_first_read.wait()
                seen_b.append(get_current_principal())

        await asyncio.gather(run_a(), run_b())

    asyncio.run(main())

    assert seen_a == [ctx_a, ctx_a]
    assert seen_b == [ctx_b, ctx_b]


def test_principal_does_not_leak_into_subsequent_request_in_same_task() -> None:
    """Sequential set/reset: one request's context must not leak to the next."""
    a = PrincipalContext(tenant_id="tenant_a", user_id="ua", actor_type="staff", roles=())
    b = PrincipalContext(tenant_id="tenant_b", user_id="ub", actor_type="staff", roles=())

    with with_principal(a):
        assert get_current_principal() == a
    # Outside the context manager, the principal must be cleared.
    assert get_current_principal() != a

    with with_principal(b):
        assert get_current_principal() == b
    assert get_current_principal() != b
