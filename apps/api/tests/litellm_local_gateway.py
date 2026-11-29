"""A local LiteLLM gateway that records each request, for the attempt-count tests.

Split from test_litellm_retry_attempts.py for the file-size cap.
"""
import asyncio
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import pytest
import httpx
import httpx2

from app.providers.contracts import AssistantToolDefinition
from app.providers.llm_call_context import LLMCallContext


def invoke(provider, caller, **overrides):
    context = LLMCallContext(tenant_id="tenant_a", purpose=caller)
    if caller == "workspace_turn":
        return provider.workspace_turn("test", context=context, tools=(
            AssistantToolDefinition(name="test", description="test", parameters={"type": "object"}),
        ))
    if caller == "transcription":
        return provider.transcribe_audio(b"test", audio_format="wav", context=context)
    if caller == "segments":
        return provider.annotate_segments("test", context=context)
    if caller == "codesign":
        return provider.generate_variant("test", context=context)
    return provider.evaluate_structured(
        "test", context=context, response_schema={"type": "object", "properties": {}}, **overrides,
    )


@pytest.fixture
def timed_out_gateway(monkeypatch):
    """Record HTTP sends before a sync read timeout or a streamed attempt's deadline."""
    requests, headers, clock = [], [], [0.0]

    def record(request):
        assert request.method == "POST" and request.url.path == "/v1/chat/completions"
        requests.append(json.loads(request.content))
        headers.append(dict(request.headers))

    def timeout(request):
        record(request)
        raise httpx.ReadTimeout("synthetic gateway read timeout", request=request)

    async def deadline(request):
        record(request)
        clock[0] += float(request.headers["x-litellm-timeout"]) + 1.0
        await asyncio.Event().wait()  # the attempt's deadline cancels this send

    # LiteLLM's four sync callers use httpx; its owned AsyncOpenAI stream uses httpx2.
    sync_gateway = httpx.MockTransport(timeout)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request",
                        lambda self, request: sync_gateway.handle_request(request))
    async_gateway = httpx2.MockTransport(deadline)

    async def send(self, request):
        return await async_gateway.handle_async_request(request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", send)
    # Client setup and imports cannot consume an attempt before its HTTP send.
    monkeypatch.setattr("app.providers.litellm_stream.monotonic", lambda: clock[0])
    monkeypatch.setattr("tenacity.wait_exponential", lambda **_kwargs: lambda _state: 0.0)
    return "http://gateway.invalid/v1", requests, headers


@pytest.fixture
def local_gateway():
    requests, headers = [], []
    stopped = Event()
    status = [None]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            headers.append(dict(self.headers.items()))
            result = status[0].pop(0) if isinstance(status[0], list) else status[0]
            if result is None:
                stopped.wait()
                return
            content = result[1] if isinstance(result, tuple) else None
            code = result[0] if isinstance(result, tuple) else result
            if code == 200:
                body = json.dumps({
                    "id": "local-response", "object": "chat.completion", "created": 0, "model": "local-model",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                                 "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                }).encode()
            else:
                body = json.dumps({'error': {
                    'message': 'synthetic failure', 'code': str(code),
                    'type': 'throttling_error' if code == 429 else 'api_error',
                }}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("x-litellm-call-id", self.headers.get("x-litellm-call-id", "local-call"))
            self.send_header("x-litellm-version", "local-version")
            self.send_header("x-litellm-attempted-retries", "2")
            self.send_header("x-litellm-model-api-base", "http://127.0.0.1/upstream")
            self.send_header("x-litellm-response-duration-ms", "5")
            self.send_header("x-private-response", "PRIVATE_HEADER_VALUE")
            if code == 429:
                self.send_header("rate_limit_type", "tokens")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", requests, status, headers
    finally:
        stopped.set()
        server.shutdown()
        server.server_close()
        thread.join()
