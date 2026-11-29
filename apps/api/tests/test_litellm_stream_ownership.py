"""Every stream owns its async client across sequential and concurrent turns."""

import asyncio
import inspect
import threading
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import openai
import litellm
import pytest

from app.providers.contracts import QuickRetryPolicy
from app.providers.litellm_stream import _Pump
from app.providers.workspace_turn_cancellation import observe_turn_cancellation
from litellm_stream_helpers import FakeStream, chunk, chunks_for, ended, record_pumps

from test_litellm_stream import CONTEXT, EVENTS, REAL_ACOMPLETION, REAL_COMPLETION, TOOLS
from test_litellm_stream import streamed as streamed


@pytest.fixture
def clients(monkeypatch):
    created = []

    def owned_client(**kwargs):
        client = openai.AsyncOpenAI(**kwargs)
        created.append(client)
        return client

    monkeypatch.setattr("app.providers.litellm_stream.AsyncOpenAI", owned_client)
    return created


def test_stream_without_done_leaves_no_pooled_connection(streamed, monkeypatch, clients):
    provider = streamed[0]
    body = "".join(f"{event}\n\n" for event in EVENTS if "[DONE]" not in event).encode()
    seen, both, release = [], threading.Event(), threading.Event()

    class KeepAlive(BaseHTTPRequestHandler):
        """Frames the body with Content-Length: the connection stays open unless the client closes it."""

        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(self.headers["Connection"])
            if len(seen) >= 3:
                if len(seen) == 4:
                    both.set()
                release.wait(5)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), KeepAlive)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    provider._base_url = f"http://127.0.0.1:{server.server_address[1]}/v1"

    monkeypatch.setattr("litellm.completion", REAL_COMPLETION)
    monkeypatch.setattr("litellm.acompletion", REAL_ACOMPLETION)
    turn = partial(provider.workspace_turn, "Write the schedule.", tools=TOOLS, context=CONTEXT)
    try:
        turn()
        turn()
        with ThreadPoolExecutor(2) as executor:
            first, later = executor.submit(turn), executor.submit(turn)
            assert both.wait(5)
            release.set()
            first.result(10)
            later.result(10)
        assert seen == ["close"] * 4
        assert len(clients) == 4
        assert all(client.is_closed() and not client._client._transport._pool.connections for client in clients)
    finally:
        release.set()
        server.shutdown()
        server.server_close()


def test_failed_gateway_connection_closes_client_and_pump(streamed, monkeypatch, clients):
    provider = streamed[0]
    pumps = record_pumps(monkeypatch)
    monkeypatch.setattr("litellm.acompletion", REAL_ACOMPLETION)
    # A bound socket without listen reliably refuses TCP without depending on external networking.
    with socket.socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        provider._base_url = f"http://127.0.0.1:{unavailable.getsockname()[1]}/v1"
        with pytest.raises((litellm.APIConnectionError, litellm.InternalServerError)):
            provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT, retry_policy=QuickRetryPolicy(max_attempts=1))
    assert len(clients) == 1 and clients[0].is_closed()
    assert ended(pumps)


def test_fast_chunks_poll_stored_cancel_state_at_half_second_intervals(streamed, monkeypatch):
    provider, _recorded, _calls, outcomes = streamed
    outcomes.append(FakeStream([chunk(reasoning_content="Planning.") for _ in range(100)] + chunks_for({
        "choices": [{"message": {"content": "Done."}}],
    })))
    clock = [0.0]
    monkeypatch.setattr("app.providers.litellm_stream.monotonic", lambda: clock[0])
    checks = []

    class AdvancingSink:
        def on_reasoning_delta(self, _text):
            clock[0] += 0.25

        def heading(self):
            return None

    with observe_turn_cancellation(lambda: checks.append(clock[0])):
        provider.workspace_turn("Hi", tools=TOOLS, context=CONTEXT, progress=AdvancingSink())
    assert checks == [index / 2 for index in range(51)]



def test_cancel_during_setup_closes_the_unawaited_stream_coroutine():
    # LiteLLM's acompletion builds the streaming coroutine in the loop's default executor, then awaits it.
    entered, release, made = threading.Event(), threading.Event(), []

    async def never_awaited():
        raise AssertionError("a cancelled setup must not send the request")

    def build():
        entered.set()
        release.wait(5)
        made.append(never_awaited())
        return made[-1]

    async def completion(**_kwargs):
        init = await asyncio.get_running_loop().run_in_executor(None, build)
        return await init

    pump = _Pump(completion, {"api_key": "test", "base_url": "http://127.0.0.1:9/v1"})
    assert entered.wait(5)
    pump.cancel()
    release.set()
    deadline = time.monotonic() + 5
    while not (made and inspect.getcoroutinestate(made[0]) == inspect.CORO_CLOSED) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert made and inspect.getcoroutinestate(made[0]) == inspect.CORO_CLOSED
