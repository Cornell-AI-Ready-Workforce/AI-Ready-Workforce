"""The provider's installed sync client at startup and at the socket boundary."""

from contextlib import nullcontext
import io
import json
import logging
from pathlib import Path
import runpy
import socket
from threading import Event

import httpx
import httpx2
import litellm
import openai
from litellm.caching.in_memory_cache import InMemoryCache
from litellm.llms.openai.common_utils import BaseOpenAILLM
import pytest

from app.core.config import get_settings
from app.providers.litellm_provider import _default_completion_fn
from app.workers import main as workers_main
from app.workers import supervisor
from litellm_stream_helpers import FakeStream, chunks_for


@pytest.fixture
def start(monkeypatch):
    previous = litellm.client_session
    monkeypatch.setattr(litellm, "client_session", None)
    monkeypatch.setattr(litellm, "in_memory_llm_clients_cache", InMemoryCache())
    monkeypatch.setattr(get_settings(), "model_provider", "litellm")
    monkeypatch.setattr(workers_main, "load_managed_secrets", lambda: None)
    monkeypatch.setattr(workers_main, "TelemetryRuntime", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(workers_main, "_run_worker", lambda *args, **kwargs: 0)
    monkeypatch.setattr("app.core.secrets.load_managed_secrets", lambda: None)
    monkeypatch.setattr(supervisor.signal, "signal", lambda *args: None)
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)

    def boot(site):
        if site == "api":
            runpy.run_path(str(Path(__file__).parents[1] / "app/main.py"))
        elif site == "worker":
            workers_main.run_worker(once=True)
        else:
            with monkeypatch.context() as child:
                child.setattr("app.core.telemetry.TelemetryRuntime", lambda *args, **kwargs: nullcontext())
                supervisor._run_child("synthetic", Event(), None)
        return litellm.client_session

    yield boot
    current = litellm.client_session
    if current is not None and current is not previous:
        current.close()


def expected_options():
    options = [(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)]
    idle = getattr(socket, "TCP_KEEPIDLE", getattr(socket, "TCP_KEEPALIVE", None))
    if idle is not None:
        options.append((socket.IPPROTO_TCP, idle, 60))
    for name, value in (("TCP_KEEPINTVL", 30), ("TCP_KEEPCNT", 3)):
        if hasattr(socket, name):
            options.append((socket.IPPROTO_TCP, getattr(socket, name), value))
    return options


@pytest.mark.parametrize("site", ["api", "worker", "supervised_worker"])
def test_startup_silences_per_request_sdk_output(site, start, monkeypatch):
    monkeypatch.setattr(litellm, "suppress_debug_info", False)
    loggers = [logging.getLogger("httpx"), logging.getLogger("httpx2")]
    for logger in loggers:
        monkeypatch.setattr(logger, "level", logging.NOTSET)
    start(site)
    assert litellm.suppress_debug_info is True
    assert [logger.level for logger in loggers] == [logging.WARNING] * 2


@pytest.mark.parametrize("site", ["api", "worker", "supervised_worker"])
@pytest.mark.parametrize("attribute", ["_transport", "_pool", "_socket_options"])
def test_startup_fails_when_a_vendor_attribute_is_missing(site, attribute, start, monkeypatch, caplog):
    client = BaseOpenAILLM._get_sync_http_client()
    target = client
    if attribute == "_pool":
        target = client._transport
    elif attribute == "_socket_options":
        target = client._transport._pool
    try:
        with monkeypatch.context() as broken:
            broken.delattr(target, attribute)
            broken.setattr(BaseOpenAILLM, "_get_sync_http_client", staticmethod(lambda: client))
            if site == "supervised_worker":
                with pytest.raises(SystemExit) as stopped:
                    start(site)
                assert stopped.value.code == 1
                assert "error_class=AttributeError" in caplog.text
            else:
                with pytest.raises(AttributeError, match=attribute):
                    start(site)
            assert litellm.client_session is None
    finally:
        client.close()


@pytest.mark.parametrize("site", ["api", "worker", "supervised_worker"])
@pytest.mark.parametrize("idle_name", ["TCP_KEEPIDLE", "TCP_KEEPALIVE", None])
def test_startup_installs_once_on_the_real_factory_client(site, idle_name, start, monkeypatch):
    for name in ("TCP_KEEPIDLE", "TCP_KEEPALIVE", "TCP_KEEPINTVL", "TCP_KEEPCNT"):
        monkeypatch.delattr(socket, name, raising=False)
    if idle_name is not None:
        monkeypatch.setattr(socket, idle_name, 101, raising=False)
        monkeypatch.setattr(socket, "TCP_KEEPINTVL", 102, raising=False)
        monkeypatch.setattr(socket, "TCP_KEEPCNT", 103, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:8080")
    monkeypatch.setenv("NO_PROXY", "bypass.invalid")
    factory = BaseOpenAILLM._get_sync_http_client
    built = []
    snapshots = []

    def build():
        client = factory()
        built.append(client)
        pools = [transport._pool for transport in (client._transport, *client._mounts.values())
                 if transport is not None]
        snapshots.append((dict(vars(client)), [(pool, dict(vars(pool))) for pool in pools]))
        return client

    monkeypatch.setattr(BaseOpenAILLM, "_get_sync_http_client", staticmethod(build))
    first, second = start(site), start(site)
    assert len(built) == 1
    assert first is second is built[0]
    assert isinstance(first._transport, httpx.HTTPTransport)
    assert first._transport._pool._socket_options == expected_options()
    client_state, pools = snapshots[0]
    assert vars(first) == client_state
    for pool, original in pools:
        if pool is first._transport._pool:
            original["_socket_options"] = expected_options()
        assert vars(pool) == original


@pytest.mark.parametrize("site", ["api", "worker", "supervised_worker"])
def test_environment_proxy_mounts_and_bypass_keep_their_defaults(site, start, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:8080")
    monkeypatch.setenv("NO_PROXY", "bypass.invalid")
    client = start(site)
    assert client is not None
    direct = client._transport_for_url(httpx.URL("https://bypass.invalid"))
    proxy = client._transport_for_url(httpx.URL("https://gateway.invalid"))
    assert direct is client._transport and proxy is not direct
    for transport in (direct, proxy):
        pool = transport._pool
        assert (pool._max_connections, pool._max_keepalive_connections, pool._keepalive_expiry) == (100, 20, 5.0)
        assert (pool._http1, pool._http2, pool._retries) == (True, False, 0)
        assert pool._ssl_context.check_hostname
    assert client.trust_env and client.follow_redirects


def test_owned_async_client_keeps_proxy_mounts_and_defaults(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:8080")
    monkeypatch.setenv("NO_PROXY", "bypass.invalid")
    snapshots = []

    def owned_client(**kwargs):
        sdk = openai.AsyncOpenAI(**kwargs)
        http = sdk._client
        snapshots.append((sdk, dict(vars(http)), [(transport._pool, dict(vars(transport._pool)))
            for transport in (http._transport, *http._mounts.values()) if transport is not None]))
        return sdk

    async def completion(**kwargs):
        sdk, client_state, pools = snapshots[0]
        http = kwargs["client"]._client
        url = httpx2.URL if isinstance(http, httpx2.AsyncClient) else httpx.URL
        direct = http._transport_for_url(url("https://bypass.invalid"))
        proxy = http._transport_for_url(url("https://gateway.invalid"))
        assert http.trust_env and http.follow_redirects
        assert direct is http._transport and proxy is not direct
        assert vars(http) == client_state
        for pool, original in pools:
            if pool is direct._pool:
                original["_socket_options"] = expected_options()
            assert vars(pool) == original
        return FakeStream(chunks_for({"choices": [{"message": {"content": "ok"}}]}))

    monkeypatch.setattr("app.providers.litellm_stream.AsyncOpenAI", owned_client)
    monkeypatch.setattr(litellm, "acompletion", completion)
    result = _default_completion_fn(model="nto.gemini-3.8-flash", custom_llm_provider="openai",
        base_url="https://bypass.invalid/v1", api_key="sk-test", timeout=480.0,
        num_retries=0, stream=True, messages=[{"role": "user", "content": "synthetic"}])
    assert result.choices[0].message.content == "ok"
    assert snapshots[0][0].is_closed()


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("site", ["api", "worker", "supervised_worker"])
@pytest.mark.parametrize("url_key", ["base_url", "api_base"])
def test_provider_requests_reach_keepalive_sockets(site, stream, url_key, start, monkeypatch):
    model = "nto.gemini-3.8-flash"
    response = {
        "id": "synthetic", "object": "chat.completion", "created": 0, "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }
    content_type = "application/json"
    if stream:
        response["object"] = "chat.completion.chunk"
        response["choices"][0]["delta"] = response["choices"][0].pop("message")
        payload = ("data: " + json.dumps(response) + "\n\ndata: [DONE]\n\n").encode()
        content_type = "text/event-stream"
    else:
        payload = json.dumps(response).encode()
    raw = (f"HTTP/1.1 200 OK\r\nContent-Type: {content_type}\r\n"
           f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n").encode() + payload
    sockets = []
    async_options = []

    async def async_gateway(transport, request):
        async_options.append(transport._pool._socket_options)
        assert request.extensions["timeout"] == {name: 480.0 for name in ("connect", "read", "write", "pool")}
        response_type = httpx2.Response if isinstance(request, httpx2.Request) else httpx.Response
        return response_type(200, headers={"Content-Type": content_type}, content=payload)

    class Wire:
        def __init__(self):
            self.response = io.BytesIO(raw)
            self.options = []
            self.sent = bytearray()

        def setsockopt(self, *option):
            self.options.append(option)

        def settimeout(self, timeout):
            assert timeout == 480.0

        def send(self, data):
            self.sent.extend(data)
            return len(data)

        def recv(self, count):
            return self.response.read(count)

        def close(self):
            pass

        def getpeername(self):
            return ("127.0.0.1", 80)

        def getsockname(self):
            return ("127.0.0.1", 12345)

    def connect(*args, **kwargs):
        wire = Wire()
        sockets.append(wire)
        return wire

    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", async_gateway)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", async_gateway)
    start(site)
    result = _default_completion_fn(
        model=model, custom_llm_provider="openai", **{url_key: "http://gateway.invalid/v1"}, api_key="sk-test",
        timeout=480.0, num_retries=0, stream=stream, messages=[{"role": "user", "content": "synthetic"}],
    )
    assert result.choices[0].message.content == "ok"
    if stream:
        assert async_options == [expected_options()]
    else:
        assert len(sockets) == 1
        for option in expected_options():
            assert option in sockets[0].options
