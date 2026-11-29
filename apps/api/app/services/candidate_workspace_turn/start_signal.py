from contextvars import ContextVar
from collections.abc import Callable


turn_started_callback: ContextVar[Callable[[str], None] | None] = ContextVar(
    "workspace_turn_started", default=None,
)


def notify_turn_started(turn_id: str) -> None:
    callback = turn_started_callback.get()
    if callback is not None:
        callback(turn_id)
