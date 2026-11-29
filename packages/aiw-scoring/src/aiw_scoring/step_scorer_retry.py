"""One invocation's per-cell budget, including its automatic recovery pass."""

from dataclasses import dataclass

MAX_CALLS = 6
TRANSPORT_RETRIES = 3
READ_TIMEOUT_ATTEMPTS = 2
RATE_LIMIT_RETRIES = 4
ROUTE_FALLBACK_RETRIES = 1
ROUTE_FALLBACK_DELAY = 5


def maximum_calls(cells):
    return cells * MAX_CALLS


def policy():
    return dict(
        maximum_calls=MAX_CALLS,
        transport_retries=TRANSPORT_RETRIES,
        read_timeout_attempts_per_stage=READ_TIMEOUT_ATTEMPTS,
        route_fallback_retries_per_stage=ROUTE_FALLBACK_RETRIES,
        route_fallback_delay_seconds=ROUTE_FALLBACK_DELAY,
        rate_limit_retries=RATE_LIMIT_RETRIES,
        recovery_passes=1,
        recovery_skips=["timeout_ended", "blocked", "code_error"],
        scope="cell_per_invocation",
    )


@dataclass
class AttemptBudget:
    calls: int = 0
    transport_retries: int = 0
    rate_retries: int = 0
    timeout_ended: bool = False
    blocked: bool = False

    @property
    def available(self):
        return not self.blocked and self.calls < MAX_CALLS

    def take(self):
        if not self.available:
            return False
        self.calls += 1
        return True

    def retry(self, rate_limited):
        field = "rate_retries" if rate_limited else "transport_retries"
        count = getattr(self, field)
        limit = RATE_LIMIT_RETRIES if rate_limited else TRANSPORT_RETRIES
        if not self.available or count >= limit:
            return None
        setattr(self, field, count + 1)
        return count
