"""Per-attempt scorer observations and the stable operational log projection."""

from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class StepsCallRecord:
    """One gateway request. ``nonce`` is the body's metadata nonce, the key of the engine's call row.

    ``status`` is the reply's HTTP status, else None. ``transport_error`` names the cause class
    of a failed call or of a failed non-2xx body read, or is job_runtime_exceeded.
    ``model_served`` is the model that the reply body names.
    ``litellm_model_id`` identifies the deployment when the gateway returns its header.
    """

    call_id: str
    nonce: str
    route: str
    model_served: str | None
    started_at: datetime
    ended_at: datetime
    timeout_seconds: float
    status: int | None
    transport_error: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    reasoning_tokens: int | None
    first_chunk_ms: int | None = None
    first_output_ms: int | None = None
    cached_tokens: int | None = None
    # Pricing keeps the pre-metrics nested-only usage input, even when observations use the top-level key.
    cost_reasoning_tokens: int | None = None
    dimension: str | None = None
    attempt: int | None = None
    connect_ms: float | None = None
    first_byte_ms: float | None = None
    headers_ms: float | None = None
    total_ms: float | None = None
    resend: int = 0
    litellm_model_id: str | None = None


def call_log_fields(record: StepsCallRecord) -> dict[str, Any]:
    fields = asdict(record)
    fields.pop("cost_reasoning_tokens")
    fields.pop("first_output_ms")
    fields["reported_reasoning_tokens"] = record.reasoning_tokens
    fields["reasoning_tokens"] = record.cost_reasoning_tokens
    return fields
