from time import monotonic


class RateLimitGuard:
    """Shared across both arm processes; a stop remains latched for this run."""

    def __init__(self, mp_context):
        self.timestamps = mp_context.Array("d", 5)
        self.count = mp_context.Value("i", 0)
        self.lock = mp_context.Lock()
        self.stopped = mp_context.Event()
        self.model_mismatch = mp_context.Event()

    def rate_limited(self, now=None):
        now = monotonic() if now is None else now
        with self.lock:
            index = self.count.value % 5
            self.timestamps[index] = now
            self.count.value += 1
            if self.count.value >= 5 and now - min(self.timestamps) <= 120:
                self.stopped.set()

    @property
    def reason(self):
        if self.model_mismatch.is_set():
            return "served_model_mismatch"
        if self.stopped.is_set():
            return "rate_limit_guard_stopped"
        return None


def is_rate_limit(error):
    text = str(error).lower()
    return (
        getattr(error, "status_code", None) == 429
        or "ratelimit" in type(error).__name__.lower()
        or any(code in text for code in ("rate_limit_exceeded", "rate_limit_error", "resource_exhausted"))
    )
