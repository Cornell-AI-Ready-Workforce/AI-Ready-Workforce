import asyncio
from collections.abc import Callable
import logging
from typing import Any

from anyio import CancelScope, CapacityLimiter, to_thread
from starlette.responses import JSONResponse

from app.schemas.workspace import CandidateWorkspaceAssistantTurnRunningResponse
from app.services.candidate_workspace_turn.start_signal import turn_started_callback


_TURN_WAIT_SECONDS = 60.0
TURN_RESPONSES: dict[int | str, dict[str, Any]] = {202: {"model": CandidateWorkspaceAssistantTurnRunningResponse}}
_BACKGROUND_TURNS: set[asyncio.Task[Any]] = set()
logger = logging.getLogger(__name__)


async def wait_turn(
    call: Callable[..., Any], args: tuple[Any, ...], limiter: CapacityLimiter, wait_seconds: float,
) -> Any:
    loop = asyncio.get_running_loop()
    started: asyncio.Future[str] = loop.create_future()
    detached = False

    def started_on_loop(turn_id: str) -> None:
        if not started.done():
            started.set_result(turn_id)

    def notify(turn_id: str) -> None:
        loop.call_soon_threadsafe(started_on_loop, turn_id)

    token = turn_started_callback.set(notify)
    try:
        task = asyncio.create_task(to_thread.run_sync(call, *args, limiter=limiter))
    finally:
        turn_started_callback.reset(token)
    _BACKGROUND_TURNS.add(task)

    def completed(done: asyncio.Task[Any]) -> None:
        _BACKGROUND_TURNS.discard(done)
        error = asyncio.CancelledError() if done.cancelled() else done.exception()
        if detached and error is not None:
            logger.error(
                "assistant_turn_background_failed turn_id=%s exception_class=%s",
                started.result(), type(error).__name__,
            )

    task.add_done_callback(completed)
    # Keep the existing cancellation shield; only the HTTP wait has a deadline.
    with CancelScope(shield=True):
        await asyncio.wait({task}, timeout=wait_seconds)
        if not task.done():
            await asyncio.wait({task, started}, return_when=asyncio.FIRST_COMPLETED)
        if task.done():
            return task.result()
        detached = True
        body = CandidateWorkspaceAssistantTurnRunningResponse(kind="running", turn_id=started.result())
        return JSONResponse(status_code=202, content=body.model_dump())
