"""Accounting metadata attached to every LLM call.

Phase 1.3 non-DB scoping. Every LiteLLM completion (or future provider call)
must travel with this context so that:

* Logs are tenant-scoped (operators can find per-tenant LLM usage).
* Rate-limit / cost dashboards can attribute calls to a tenant.
* Phase 1.5 RLS is mirrored at the AI boundary: an LLM call without a
  resolved tenant is suspect.
* Phase 1.11 session-creation snapshots can flow ``case_version`` /
  ``rubric_version`` / ``scorer_version`` into the score provenance.

Production calls carry tenant attribution. The only non-tenant alternative is
the explicit sim-harness exclusion marker; a missing context is invalid.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from collections.abc import Callable
from contextvars import ContextVar
from threading import Event
from typing import Literal, TypeAlias
from uuid import uuid4


@dataclass(frozen=True)
class LLMCallContext:
    """Tenant + assessment metadata for a single LLM call."""

    tenant_id: str
    purpose: str
    session_id: str | None = None
    job_id: str | None = None
    case_id: str | None = None
    case_version: str | None = None
    rubric_version: str | None = None
    scorer_version: str | None = None
    prompt_pack_version: str | None = None
    score_run_id: str | None = None
    dimension: str | None = None
    assistant_turn_id: str | None = None
    request_message_id: str | None = None
    step_index: int | None = None
    tool_invocation_id: str | None = None

    @property
    def accounting_scope(self) -> Literal["tenant_production"]:
        return "tenant_production"

    def as_log_dict(self) -> dict[str, str | int | None]:
        """Return a dict suitable for inclusion in a structured log line."""
        return asdict(self)


@dataclass(frozen=True)
class ExcludedSimLLMCallContext:
    """Explicitly exclude the env-only simulation harness from tenant spend."""

    accounting_scope: Literal["excluded_sim"] = "excluded_sim"
    reason: Literal["sim_harness"] = "sim_harness"

    def as_log_dict(self) -> dict[str, str]:
        return asdict(self)


LLMAccountingContext: TypeAlias = LLMCallContext | ExcludedSimLLMCallContext

EXCLUDED_SIM_LLM_CALL_CONTEXT = ExcludedSimLLMCallContext()


@dataclass
class LLMCallAttempt:
    """Defer accounting until the feedback hedge resolves the attempt after structured-output validation."""

    hedge_role: str
    record: Callable[..., None] | None = None
    completed_log: Callable[..., None] | None = None
    winner_event: Event | None = None
    trace_id: str = field(default_factory=lambda: str(uuid4()))

    def finish(self, *, winner: bool) -> None:
        if self.record is not None:
            self.record(hedge_role=self.hedge_role, winner=winner)
        if self.completed_log is not None:
            self.completed_log(hedge_role=self.hedge_role, winner=winner)


current_llm_call_attempt: ContextVar[LLMCallAttempt | None] = ContextVar("llm_call_attempt", default=None)
current_llm_progress: ContextVar[Callable[[], None] | None] = ContextVar("llm_progress", default=None)


class JobOwnershipLost(RuntimeError):
    """The job's lease heartbeat observed a superseding claim."""


class JobRuntimeExceeded(RuntimeError):
    """The job reached its runtime cap before another provider attempt."""


# Scoring and hedge threads inherit these guards through copy_context().
current_job_ownership_lost: ContextVar[Event | None] = ContextVar("job_ownership_lost", default=None)
current_job_deadline: ContextVar[float | None] = ContextVar("job_deadline", default=None)
