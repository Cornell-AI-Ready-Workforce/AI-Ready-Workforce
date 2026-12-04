"""Streamed provider attempts for workspace turns (L530).

An attempt streams the completion with usage, passes reasoning deltas to the progress sink,
enforces the request timeout as an absolute deadline, and rebuilds one response in the
non-streamed shape that the parser, cost, call record and logs read.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass, field
from queue import Empty, Queue
from threading import Lock, Thread
from time import monotonic
from typing import TYPE_CHECKING, Any, Callable, cast

from openai import AsyncOpenAI
from psycopg import Error as PsycopgError
from sqlalchemy.exc import DBAPIError, DisconnectionError, TimeoutError as PoolTimeoutError

from app.providers.llm_call_context import LLMCallContext
from app.providers.tcp_keepalive import configure_tcp_keepalive
from app.providers.workspace_turn_cancellation import current_turn_cancel_check, read_turn_stop, turn_stop_key

if TYPE_CHECKING:
    from litellm import ModelResponse

    from app.providers.litellm_provider import _CompletionContext

_DURATION_HEADER = "x-litellm-response-duration-ms"
_STOP_POLL_SECONDS = 0.5
_DURABLE_STOP_POLL_SECONDS = 5.0
logger = logging.getLogger(__name__)


@dataclass
class StreamState:
    received: bool = False
    started_at: float = 0.0
    first_chunk_ms: int | None = None
    first_output_ms: int | None = None
    reported_usage: Any = None
    clock: Callable[[], float] = field(default_factory=lambda: monotonic)

    def observe(self, chunk: Any) -> None:
        # The pump observes receipt, before queueing or any slow progress callback.
        elapsed = None
        if self.first_chunk_ms is None:
            elapsed = round((self.clock() - self.started_at) * 1000)
            self.first_chunk_ms = elapsed
        if self.first_output_ms is not None:
            return
        index = 0
        while index < len(chunk.choices):
            delta = chunk.choices[index].delta
            visible = bool(getattr(delta, "content", None))
            if not visible:
                tools = getattr(delta, "tool_calls", None) or ()
                tool_index = 0
                while tool_index < len(tools):
                    tool = tools[tool_index]
                    if getattr(getattr(tool, "function", None), "arguments", None):
                        visible = True
                        break
                    tool_index += 1
            if visible:
                self.first_output_ms = elapsed if elapsed is not None else round(
                    (self.clock() - self.started_at) * 1000)
                return
            index += 1


class _SetupExecutor(ThreadPoolExecutor):
    """The pump loop's default executor. LiteLLM's acompletion builds the streaming coroutine here and
    then awaits it; a cancel before the build returns drops it unawaited, so close it at loop end."""

    def __init__(self) -> None:
        super().__init__(thread_name_prefix="litellm-stream-setup")
        self._built: list[Any] = []
        self._built_lock = Lock()
        self._loop_ended = False

    def submit(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any:
        return super().submit(self._track, fn, *args, **kwargs)

    def _track(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        result = fn(*args, **kwargs)
        if asyncio.iscoroutine(result):
            with self._built_lock:
                if self._loop_ended:
                    result.close()
                else:
                    self._built.append(result)
        return result

    def close_unawaited(self) -> None:
        with self._built_lock:
            self._loop_ended = True
            built, self._built = self._built, []
        for coroutine in built:
            if inspect.getcoroutinestate(coroutine) == inspect.CORO_CREATED:
                coroutine.close()


class _Pump:
    """Own one async client and loop, including connection setup before response headers."""

    def __init__(self, completion: Callable[..., Any], kwargs: dict[str, Any], state: StreamState | None = None) -> None:
        self.items: Queue[tuple[str, Any]] = Queue()
        self._state = state
        self._lock = Lock()
        self._cancelled = False
        self.finished = False  # the worker has stopped reading; only close() and one last item remain
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task | None = None
        self._thread = Thread(target=copy_context().run, args=(self._run, completion, kwargs),
                              name="litellm-stream-pump", daemon=True)
        self._thread.start()

    def _run(self, completion: Callable[..., Any], kwargs: dict[str, Any]) -> None:
        loop = asyncio.new_event_loop()
        setup = _SetupExecutor()
        loop.set_default_executor(setup)
        asyncio.set_event_loop(loop)
        with self._lock:
            self._loop = loop
        try:
            loop.run_until_complete(self._consume(completion, kwargs))
        except BaseException as exc:  # the caller raises it
            self.items.put(("error", exc))
        finally:
            with self._lock:
                self.finished = True
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
            setup.close_unawaited()
            # close() does not wait for a running system resolver; its cancelled future cannot connect.
            loop.close()
            asyncio.set_event_loop(None)

    async def _consume(self, completion: Callable[..., Any], kwargs: dict[str, Any]) -> None:
        with self._lock:
            self._task = asyncio.current_task()
            if self._cancelled:
                return
        # LiteLLM caches clients. Supplying an owned client prevents reuse across pump loops.
        async with AsyncOpenAI(api_key=kwargs["api_key"], base_url=kwargs.get("base_url") or kwargs["api_base"],
                               max_retries=0) as client:
            configure_tcp_keepalive(client._client)
            stream = await completion(**kwargs, client=client)
            try:
                async for chunk in stream:
                    if self._state is not None:
                        self._state.observe(chunk)
                    self.items.put(("chunk", chunk))
            finally:
                await stream.aclose()
            self.items.put(("end", stream))

    def cancel(self) -> None:
        """Interrupt connecting or reading, then wait for stream and client cleanup."""
        try:
            with self._lock:
                if not self._cancelled:
                    self._cancelled = True
                    if not self.finished and self._loop is not None and self._task is not None:
                        self._loop.call_soon_threadsafe(self._task.cancel)
            self._thread.join(1.0)
            if not self._thread.is_alive():
                return
            error_class = "StreamPumpStillRunning"
        except Exception as exc:
            error_class = type(exc).__name__
        logger.error("provider_litellm_stream_cleanup_failed error_class=%s", error_class)


def stream_completion(
    completion: Callable[..., Any],
    kwargs: dict[str, Any],
    *,
    call: _CompletionContext,
    state: StreamState,
) -> ModelResponse:
    from litellm import Timeout, stream_chunk_builder

    state.received = False
    state.first_chunk_ms = state.first_output_ms = None
    state.reported_usage = None
    # Use the provider-passed attempt timeout, including remaining turn time on retries.
    # Workspace limits use assistant_turn_request_timeout_seconds; the stale window also includes
    # session_executor_timeout_seconds and the lifecycle margin (_assistant_turn_stale_after).
    deadline = monotonic() + float(kwargs["timeout"])
    # Each attempt owns its connection; no other turn can inherit a cancelled connection.
    pump = _Pump(completion, {**kwargs, "stream_options": {"include_usage": True},
                              "headers": {**kwargs["headers"], "Connection": "close"}}, state)
    chunks: list[Any] = []
    check_cancelled = current_turn_cancel_check.get()
    context = call.context
    stop_key = None
    if (
        isinstance(context, LLMCallContext)
        and context.session_id and context.assistant_turn_id and context.request_message_id
    ):
        stop_key = turn_stop_key(context.tenant_id, context.session_id, context.assistant_turn_id)
    next_cancel_check = monotonic()
    next_durable_check = next_cancel_check
    stop_signalled = False
    try:
        while True:
            if check_cancelled is not None and (now := monotonic()) >= next_cancel_check:
                stop_signal = read_turn_stop(stop_key) if stop_key is not None else None
                if stop_signal:
                    stop_signalled = True
                    break
                checked_at = monotonic()
                if stop_signal is None or checked_at >= next_durable_check:
                    try:
                        check_cancelled()
                    except (DBAPIError, DisconnectionError, PoolTimeoutError, PsycopgError) as exc:
                        logger.warning("workspace_turn_stop_poll_failed error_class=%s", type(exc).__name__)
                        next_durable_check = checked_at + _STOP_POLL_SECONDS
                    else:
                        next_durable_check = checked_at + _DURABLE_STOP_POLL_SECONDS
                next_cancel_check = min(now + _STOP_POLL_SECONDS, next_durable_check)
            remaining = deadline - monotonic()
            try:
                if remaining > 0:
                    wait = min(remaining, max(0, next_cancel_check - monotonic())) if check_cancelled else remaining
                    kind, value = pump.items.get(timeout=wait)
                elif pump.finished:  # a late caller still reads a stream the worker read to its end
                    kind, value = pump.items.get()
                else:
                    raise Empty
            except Empty:
                if monotonic() < deadline:
                    continue
                raise Timeout(message="provider_litellm_stream_deadline", model=kwargs["model"],
                              llm_provider="openai") from None
            if kind == "error":
                raise value
            if kind == "end":
                stream = value
                break
            state.received = True
            chunks.append(value)
            for choice in value.choices:
                text = getattr(choice.delta, "reasoning_content", None)
                if text and call.progress is not None:
                    call.progress.on_reasoning_delta(text)
    finally:
        pump.cancel()  # stops the worker after a deadline or a caller error; no effect once it has finished
    if stop_signalled and check_cancelled is not None:
        # Interrupt the socket first. The durable check still decides the turn's outcome.
        check_cancelled()
        raise RuntimeError("workspace_turn_stop_signal_without_marker")
    response = stream_chunk_builder(chunks, messages=kwargs["messages"])
    if response is None:
        raise RuntimeError("provider_litellm_stream_empty")
    # LiteLLM fails an OpenAI chat stream that ends with no finish reason. On any other stream it adds a
    # "stop" finish chunk when the upstream sent none, so a cut stream would rebuild as complete.
    if stream.received_finish_reason is None:
        raise RuntimeError("provider_litellm_stream_incomplete")
    # Keep only the first chunk's hidden params (the gateway headers). The builder adds its own catalog
    # response_cost, which cost capture would record as provider_reported, and it returns the first
    # chunk's dict, so drop that key. On a stream the duration header times only the gateway's wait for
    # response headers, so the record keeps no gateway duration.
    hidden = dict(chunks[0]._hidden_params)
    hidden.pop("response_cost", None)
    hidden["additional_headers"] = {
        key: value for key, value in (hidden.get("additional_headers") or {}).items()
        if key.lower().removeprefix("llm_provider-") != _DURATION_HEADER
    }
    response._hidden_params = hidden
    # Chat chunks rebuild as a ModelResponse; the text-completion branch never applies here.
    rebuilt = cast("ModelResponse", response)
    # LiteLLM estimates usage when no upstream chunk carried it. With include_usage set, that is a gateway
    # fault: log it, and leave tokens null so cost capture records the call as unpriced.
    # The wrapper strips upstream usage from yielded chunks and emits synthesized usage at the end.
    # Its retained chunks preserve the upstream usage; neither the observer nor the rebuilt response does.
    for item in reversed(stream.chunks):
        usage = getattr(item, "usage", None)
        if usage is not None:
            state.reported_usage = usage
            break
    if state.reported_usage is None:
        from app.providers.litellm_provider import LiteLLMProvider

        LiteLLMProvider._emit_call_log(event="llm_stream_usage_missing", model=call.model, context=call.context,
                                       call_id=call.call_id, trace_id=call.trace_id, level=logging.ERROR)
        delattr(rebuilt, "usage")  # set at runtime, so the type does not declare it
    message = rebuilt.choices[0].message
    reasoning = getattr(message, "reasoning_content", None)
    if reasoning and not getattr(message, "thinking_blocks", None):
        message.thinking_blocks = [{"type": "thinking", "thinking": reasoning}]
    return rebuilt
