"""Fake LiteLLM streams and gateways for provider tests: workspace turns always stream (L530)."""

from __future__ import annotations

import asyncio
from http.server import BaseHTTPRequestHandler
from threading import Event, Thread
from typing import Any

from litellm import ModelResponseStream

_DELTA_FIELDS = ("content", "reasoning_content", "tool_calls")
USAGE = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}


class FakeStream:
    """Yields chunks, waits on ``block`` if set, then raises ``error`` if set; ``close()`` records the close.

    Like LiteLLM's stream wrapper, ``received_finish_reason`` is set only once a chunk carried a finish reason.
    """

    def __init__(self, chunks: list[Any], error: BaseException | None = None, block: Event | None = None) -> None:
        self.chunks = chunks
        self.error = error
        self.block = block
        self.completion_stream = self
        self.closed = False
        self.received_finish_reason: str | None = None

    def __iter__(self):
        for item in self.chunks:
            for choice in item.choices:
                self.received_finish_reason = choice.finish_reason or self.received_finish_reason
            yield item
        if self.block is not None:
            self.block.wait()
        if self.error is not None:
            raise self.error

    def close(self) -> None:
        self.closed = True

    async def __aiter__(self):
        for item in self.chunks:
            for choice in item.choices:
                self.received_finish_reason = choice.finish_reason or self.received_finish_reason
            yield item
        while self.block is not None and not self.block.is_set():
            await asyncio.sleep(0.01)
        if self.error is not None:
            raise self.error

    async def aclose(self) -> None:
        self.closed = True


def chunk(**delta: Any) -> ModelResponseStream:
    return ModelResponseStream(id="fake-stream", model="test", choices=[{"index": 0, "delta": delta}])


def chunks_for(response: dict[str, Any]) -> list[ModelResponseStream]:
    """Split one non-streamed response dict into the chunks a gateway streams, usage chunk last."""
    choice = response["choices"][0]
    message = choice.get("message") or {}
    delta: dict[str, Any] = {"role": "assistant"}
    delta.update({key: message[key] for key in _DELTA_FIELDS if message.get(key) is not None})
    if "tool_calls" in delta:
        delta["tool_calls"] = [{**call, "index": index} for index, call in enumerate(delta["tool_calls"])]
    finish = choice.get("finish_reason") or ("tool_calls" if "tool_calls" in delta else "stop")
    return [
        ModelResponseStream(id=response.get("id", "fake-stream"), model=response.get("model", "test"),
                            choices=[{"index": 0, "delta": delta}]),
        ModelResponseStream(id="fake-stream", model="test", choices=[{"index": 0, "delta": {}, "finish_reason": finish}]),
        ModelResponseStream(id="fake-stream", model="test", choices=[], usage=response.get("usage") or USAGE),
    ]


def as_completion(kwargs: dict[str, Any], value: Any) -> Any:
    """Return a fixture response in the shape the request asked for: a stream when ``stream`` is set."""
    if not isinstance(value, dict):
        return value
    response = value if "choices" in value else {"choices": [{"message": value}]}
    return FakeStream(chunks_for(response)) if kwargs.get("stream") else response


class Endless(FakeStream):
    """Sends a reasoning delta every 10 ms until ``stop`` is set. The ``streamed`` fixture stubs time.sleep."""

    def __init__(self, stop: Event) -> None:
        super().__init__([])
        self.stop = stop

    def __iter__(self):
        while not self.stop.wait(0.01):
            yield chunk(reasoning_content="More planning. ")

    async def __aiter__(self):
        while not self.stop.is_set():
            await asyncio.sleep(0.01)
            yield chunk(reasoning_content="More planning. ")


def record_pumps(monkeypatch: Any) -> list[Thread]:
    """Record each pump thread the stream module starts in this test. Workers left by other tests stay out."""
    started: list[Thread] = []

    def start(*args: Any, **kwargs: Any) -> Thread:
        started.append(Thread(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr("app.providers.litellm_stream.Thread", start)
    return started


def ended(pumps: list[Thread]) -> bool:
    """Wait up to 5 s for each pump; the limit only bounds a hang. True if pumps started and all have ended."""
    for thread in pumps:
        thread.join(5)
    return bool(pumps) and not any(thread.is_alive() for thread in pumps)


class Heartbeats(BaseHTTPRequestHandler):
    """Sends SSE headers, then only keep-alive comments: every socket read succeeds and no chunk arrives."""

    protocol_version = "HTTP/1.1"  # the caller shuts down HTTP/1.1 sockets only

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            while True:
                self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
                Event().wait(0.05)  # the streamed fixture stubs time.sleep
        except OSError:
            return

    def log_message(self, *_args) -> None:
        return
