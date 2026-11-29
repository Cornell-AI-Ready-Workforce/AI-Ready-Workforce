"""The steps judge transport's own connect and TLS handshake, and open_steps_transport.

Split from test_steps_transport.py for the 20,000-byte file cap. No test opens a network
connection: the handshake test supplies a resolved AF_UNIX listener.
"""

import contextvars
import errno
import socket
import ssl
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from aiw_scoring.engine_api import TransportError
from test_steps_transport import CONTEXT, ROUTE, at_once, body, call_lines, transport
from test_steps_transport import gateways as gateways, open_transport as open_transport

from app.core.config import get_settings
from app.providers.llm_call_context import (
    JobOwnershipLost,
    JobRuntimeExceeded,
    current_job_deadline,
    current_job_ownership_lost,
)
from app.providers.model_catalog import fetch_model_catalog, required_model_ids
from app.services import steps_transport
from app.services.steps_transport import (
    ROUTE_MISMATCH, STEPS_CARD_MODEL, STEPS_CARD_ROUTE, STEPS_JUDGE_MODEL, STEPS_JUDGE_ROUTE,
    StepsTransport, open_steps_transport,
)


def own_connect(base_url, deadline):
    """A transport that opens its own sockets (no connect hook)."""
    return StepsTransport(
        base_url=base_url, api_key="sk-test", deadline=deadline, ownership_lost=threading.Event(), context=CONTEXT
    )


@pytest.mark.parametrize("family", [socket.AF_INET, socket.AF_INET6])
@pytest.mark.parametrize("idle_name", ["TCP_KEEPIDLE", "TCP_KEEPALIVE", None])
def test_call_socket_enables_keepalive_before_tls(family, idle_name, monkeypatch):
    for name in ("TCP_KEEPIDLE", "TCP_KEEPALIVE", "TCP_KEEPINTVL", "TCP_KEEPCNT"):
        monkeypatch.delattr(socket, name, raising=False)
    expected = [(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)]
    if idle_name is not None:
        monkeypatch.setattr(socket, idle_name, 101, raising=False)
        monkeypatch.setattr(socket, "TCP_KEEPINTVL", 102, raising=False)
        monkeypatch.setattr(socket, "TCP_KEEPCNT", 103, raising=False)
        expected += [(socket.IPPROTO_TCP, option, value) for option, value in ((101, 60), (102, 30), (103, 3))]
    steps = own_connect("https://litellm.local", time.monotonic() + 600)
    sock = Mock(spec=socket.socket)
    monkeypatch.setattr(socket, "socket", lambda *args: sock)
    monkeypatch.setattr(
        steps_transport, "resolve", lambda *args: [(family, socket.SOCK_STREAM, 0, "", ("fake", 443))]
    )

    def wrap(raw, **kwargs):
        for option in expected:
            raw.setsockopt.assert_any_call(*option)
        assert raw is sock and kwargs == {"server_hostname": "litellm.local"}
        return raw

    monkeypatch.setattr(steps._tls, "wrap_socket", wrap)
    assert steps._open(time.monotonic() + 600) is sock


def test_keepalive_timeout_during_recv_is_a_plain_call_failure(caplog):
    caplog.set_level("INFO", logger="aiw.llm")
    sock = Mock(spec=socket.socket)
    sock.recv_into.side_effect = OSError(errno.ETIMEDOUT, "keepalive timed out")
    steps = transport(lambda end: sock, deadline=time.monotonic() + 100)

    assert steps.send(body()) == TransportError("TimeoutError", timeout=True)
    assert [row.transport_error for row in steps.records()] == ["TimeoutError"]
    assert [row["transport_error"] for row in call_lines(caplog, "steps_judge_call")] == ["TimeoutError"]
    sock.close.assert_called_once()


def test_open_captures_progress_for_engine_threads(gateways, open_transport):
    called_on = []
    steps = open_transport(gateways(at_once(200)), lambda: called_on.append(threading.get_ident()))
    with ThreadPoolExecutor(max_workers=1) as pool:
        assert pool.submit(steps.send, body()).result().status == 200
    assert len(called_on) == 1 and called_on[0] != threading.get_ident()


def test_the_default_connect_stops_at_the_call_end_before_it_connects(monkeypatch):
    def connect(*_args):
        raise AssertionError("connect called")

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(steps_transport, "MIN_CALL_SECONDS", -1.0)
    steps = own_connect("http://127.0.0.1:9", time.monotonic() - 0.5)

    with pytest.raises(JobRuntimeExceeded, match="^job_runtime_exceeded$"):
        steps.send(body())

    assert [row.transport_error for row in steps.records()] == ["job_runtime_exceeded"]


def test_the_tls_handshake_verifies_the_gateway_and_ends_at_the_job_deadline(monkeypatch):
    monkeypatch.setattr(steps_transport, "MIN_CALL_SECONDS", 0.0)
    stop = threading.Event()
    with tempfile.TemporaryDirectory() as folder, socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        path = str(Path(folder) / "gateway.sock")
        listener.bind(path)
        listener.listen()
        listener.settimeout(5)

        def silent():
            try:
                peer, _ = listener.accept()
            except OSError:
                return
            with peer:
                stop.wait(5)  # accepts the connection and never speaks

        thread = threading.Thread(target=silent, daemon=True)
        thread.start()
        address = [(socket.AF_UNIX, socket.SOCK_STREAM, 0, "", path)]
        monkeypatch.setattr(steps_transport, "resolve", lambda *_args: address)
        steps = own_connect("https://litellm.local", time.monotonic() + 0.3)
        assert steps._tls.verify_mode == ssl.CERT_REQUIRED and steps._tls.check_hostname
        started = time.monotonic()
        try:
            with pytest.raises(JobRuntimeExceeded, match="^job_runtime_exceeded$"):
                steps.send(body())
            assert time.monotonic() - started < 1.5
        finally:
            stop.set()
            thread.join(5)

    assert [(row.status, row.transport_error) for row in steps.records()] == [(None, "job_runtime_exceeded")]


def catalog(*model_ids):
    """A gateway catalog with all required defaults and any extra routes."""

    class Models:
        status_code = 200

        def json(self):
            return {"data": [{"id": model_id} for model_id in (*required_model_ids(), *model_ids)]}

    return fetch_model_catalog(base_url="https://litellm.local", api_key="sk-test", http_get=lambda *a, **k: Models())


def open_on_job_thread(deadline, lost, *, context=CONTEXT):
    """open_steps_transport in a copy of the context, with the job variables that the lease sets."""

    def job():
        current_job_ownership_lost.set(lost)
        current_job_deadline.set(deadline)
        return open_steps_transport(context=context)

    return contextvars.copy_context().run(job)


@pytest.fixture
def litellm_settings(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "model_provider", "litellm")
    monkeypatch.setattr(settings, "litellm_base_url", "https://litellm.local")
    monkeypatch.setattr(settings, "litellm_api_key", "sk-test")
    return settings


def test_open_steps_transport_takes_the_exact_judge_route_and_the_job_context(monkeypatch, litellm_settings):
    both, other = catalog("gemini/gemini-4-hydrogen", ROUTE), catalog("gemini/gemini-4-hydrogen")
    assert other.resolved_models_by_supported["gemini/gemini-4-hydrogen"] == "gemini/gemini-4-hydrogen"
    monkeypatch.setattr(steps_transport, "get_model_catalog_snapshot", lambda: both)
    lost = threading.Event()
    with pytest.raises(RuntimeError, match="^steps_transport_job_context_missing$"):
        open_steps_transport(context=CONTEXT)
    with pytest.raises(RuntimeError, match="^steps_transport_job_context_missing$"):
        open_on_job_thread(None, lost)
    steps = open_on_job_thread(time.monotonic() + 1.0, lost)
    monkeypatch.setattr(steps_transport, "get_model_catalog_snapshot", lambda: other)
    with pytest.raises(RuntimeError, match="^provider_model_unavailable$"):
        open_on_job_thread(time.monotonic() + 1800, lost)
    monkeypatch.setattr(litellm_settings, "litellm_api_key", " ")
    with pytest.raises(RuntimeError, match="^provider_litellm_api_key_missing$"):
        open_on_job_thread(time.monotonic() + 1800, lost)

    assert steps.route == STEPS_JUDGE_ROUTE == ROUTE
    # An engine worker thread has no job context; the transport keeps the job's deadline and lease.
    with ThreadPoolExecutor(max_workers=1) as pool:
        with pytest.raises(JobRuntimeExceeded):
            pool.submit(steps.send, body()).result()
        lost.set()
        with pytest.raises(JobOwnershipLost):
            pool.submit(steps.send, body()).result()


def test_open_steps_transport_refuses_an_unknown_purpose(monkeypatch, litellm_settings):
    monkeypatch.setattr(steps_transport, "get_model_catalog_snapshot", lambda: catalog(ROUTE))
    context = replace(CONTEXT, purpose="steps_unknown")

    with pytest.raises(RuntimeError, match="^steps_transport_purpose_unsupported$"):
        open_on_job_thread(time.monotonic() + 600, threading.Event(), context=context)


def test_open_steps_transport_requires_the_exact_card_route(monkeypatch, litellm_settings):
    context = replace(CONTEXT, purpose="steps_cards")
    other = catalog("nto.gemini-4-argon")
    assert other.resolved_models_by_supported["gemini/gemini-4-hydrogen"] == "gemini/gemini-4-hydrogen"
    monkeypatch.setattr(steps_transport, "get_model_catalog_snapshot", lambda: other)
    with pytest.raises(RuntimeError, match="^provider_model_unavailable$"):
        open_on_job_thread(time.monotonic() + 600, threading.Event(), context=context)

    monkeypatch.setattr(steps_transport, "get_model_catalog_snapshot", lambda: catalog(ROUTE))
    assert open_on_job_thread(time.monotonic() + 600, threading.Event(), context=context).route == ROUTE
    assert STEPS_CARD_ROUTE == STEPS_JUDGE_ROUTE == ROUTE
    assert STEPS_CARD_MODEL == STEPS_JUDGE_MODEL == "gemini/gemini-4-hydrogen"


def test_a_body_for_another_route_is_refused_without_a_request(gateways):
    gateway = gateways(at_once(200))
    steps = transport(gateway)

    with pytest.raises(RuntimeError, match=f"^{ROUTE_MISMATCH}$"):
        steps.send(body(route="gemini/gemini-4-hydrogen"))

    assert gateway.threads == [] and steps.records() == ()
    with pytest.raises(RuntimeError, match="^provider_litellm_base_url_invalid$"):
        StepsTransport(
            base_url="litellm.local", api_key="k", deadline=1.0, ownership_lost=threading.Event(), context=CONTEXT
        )
