"""Verified principal context (Phase 2A.1).

A frozen dataclass + ContextVar that holds the current request's
cryptographically verified principal. Read by the SQLAlchemy
``after_begin`` event listener to set the Postgres
``app.current_tenant_id`` GUC; consumed by the worker dispatch loop and
any background-task wrapper.

**Design rule (load-bearing):** the principal is only ever set after full
crypto verification of the inbound credential. Decoded-but-unverified
tokens, hosts, slugs, and client headers must NEVER drive the principal —
they may select the tenant *experience* (routing/UX), never the tenant
*authorization* boundary that RLS enforces.

Mirrors :mod:`app.core.request_context`'s shape so existing patterns are
familiar; the actor-type validation layer is the load-bearing addition.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
from typing import Iterator, Literal


ActorType = Literal["staff", "candidate_launch", "candidate_session", "worker", "dev_bootstrap", "operator"]


_ALLOWED_ACTOR_TYPES: frozenset[str] = frozenset(
    {"staff", "candidate_launch", "candidate_session", "worker", "dev_bootstrap", "operator"}
)


@dataclass(frozen=True)
class PrincipalContext:
    """Verified actor + tenant binding for the current request or job.

    Frozen so it can never be mutated after verification. Hashable so it
    can be used as a key, e.g. for per-tenant per-actor caches.
    """

    tenant_id: str
    user_id: str
    actor_type: ActorType
    roles: tuple[str, ...] = field(default_factory=tuple)
    # Server-owned policy for verified employee launches, never a token claim.
    shared_tier_only: bool = False

    def __post_init__(self) -> None:
        if self.actor_type not in _ALLOWED_ACTOR_TYPES:
            raise ValueError(
                f"actor_type must be one of {sorted(_ALLOWED_ACTOR_TYPES)}; "
                f"got {self.actor_type!r}"
            )


@dataclass(frozen=True)
class PlatformOperatorContext:
    """Verified platform actor with no tenant binding or tenant roles."""

    subject: str
    actor_type: Literal["platform_operator"] = field(
        default="platform_operator",
        init=False,
    )
    # Set only when an operator API key authenticated the request; None for a password session.
    api_key_id: str | None = None

    def __post_init__(self) -> None:
        if not self.subject:
            raise ValueError("platform operator subject must not be empty")


VerifiedPrincipal = PrincipalContext | PlatformOperatorContext


_current_principal_var: ContextVar[VerifiedPrincipal | None] = ContextVar(
    "current_principal", default=None
)


def set_current_principal(
    principal: VerifiedPrincipal | None,
) -> Token[VerifiedPrincipal | None]:
    """Set the current principal and return a Token for ``reset_current_principal``."""
    return _current_principal_var.set(principal)


def reset_current_principal(token: Token[VerifiedPrincipal | None]) -> None:
    """Restore the prior principal value paired with the token."""
    _current_principal_var.reset(token)


def get_current_principal() -> VerifiedPrincipal | None:
    """Return the current principal (or ``None`` when unset / unverified)."""
    return _current_principal_var.get()


@contextmanager
def with_principal(principal: VerifiedPrincipal | None) -> Iterator[None]:
    """Context manager that sets and auto-resets the principal.

    Use this inside worker handlers, background tasks, and any post-response
    work that needs DB access. The reset runs on both normal exit and
    exceptions so a leaked context cannot bleed into the next operation on
    the same task.
    """
    token = _current_principal_var.set(principal)
    try:
        yield
    finally:
        _current_principal_var.reset(token)
