from __future__ import annotations

from decimal import Decimal
from scripts.agent_bundle_ab.constants import (
    GROUNDING_BENCHMARK_ASKS,
)


def _conservative_call_reservation(
    *,
    projected_cost_usd: str | Decimal,
    planned_call_count_estimate: int,
    historical_maximum_cost_usd: str | Decimal,
    hard_cap_usd: Decimal,
) -> Decimal:
    if planned_call_count_estimate <= 0:
        raise ValueError("planned call count must be positive")
    projected_per_call = Decimal(str(projected_cost_usd)) / Decimal(
        planned_call_count_estimate
    )
    reservation = max(
        projected_per_call,
        Decimal(str(historical_maximum_cost_usd)),
    )
    if reservation <= 0 or reservation > hard_cap_usd:
        raise ValueError("priced call reservation outside hard cap")
    return reservation


def _grounding_benchmark_projection(
    *,
    case_count: int,
    maximum_cost_per_call_usd: str | Decimal,
    remaining_budget_usd: str | Decimal,
) -> Decimal:
    if case_count <= 0:
        raise SystemExit("assistant packets are required")
    maximum = Decimal(str(maximum_cost_per_call_usd))
    planned_calls = case_count * len(GROUNDING_BENCHMARK_ASKS) * 2
    projected = maximum * Decimal(planned_calls)
    if maximum <= 0 or projected <= 0:
        raise SystemExit("grounding benchmark pricing unavailable")
    if projected > Decimal(str(remaining_budget_usd)):
        raise SystemExit("grounding benchmark projected cost exceeds remaining budget")
    return projected
