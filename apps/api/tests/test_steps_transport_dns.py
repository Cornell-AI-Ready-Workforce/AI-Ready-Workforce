"""The DNS caller stops at its deadline while a daemon resolver may finish later."""

import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest
from aiw_scoring.engine_api import TransportError
from test_steps_transport import body, call_lines
from test_steps_transport_connect import own_connect

from app.services import steps_transport
from app.providers.llm_call_context import JobRuntimeExceeded


@pytest.mark.parametrize("deadline", ["call", "job"])
def test_stalled_dns_caller_ends_at_deadline_while_daemon_finishes_later(deadline, monkeypatch):
    started_lookup, release_lookup = threading.Event(), threading.Event()
    resolvers = []
    def stalled_lookup(*_args, **_kwargs):
        resolvers.append(threading.current_thread())
        started_lookup.set()
        release_lookup.wait(2)
        return [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", 9))]

    monkeypatch.setattr(socket, "getaddrinfo", stalled_lookup)
    monkeypatch.setattr(steps_transport, "CALL_TIMEOUT_SECONDS", 0.06)
    monkeypatch.setattr(steps_transport, "MIN_CALL_SECONDS", 0.0)
    steps = own_connect("http://litellm.local", time.monotonic() + 100)
    open_socket = Mock(side_effect=AssertionError("Timed-out DNS must not open a data socket"))
    monkeypatch.setattr(socket, "socket", open_socket)
    if deadline == "job":
        steps._deadline = time.monotonic() + 0.06
    started = time.monotonic()
    try:
        if deadline == "job":
            with pytest.raises(JobRuntimeExceeded, match="^job_runtime_exceeded$"):
                steps.send(body())
        else:
            assert steps.send(body()) == TransportError("TimeoutError", timeout=True)
        assert time.monotonic() - started < 0.25
        assert started_lookup.is_set()
        assert all(thread.daemon and thread.is_alive() for thread in resolvers)
        expected = "job_runtime_exceeded" if deadline == "job" else "TimeoutError"
        assert [row.transport_error for row in steps.records()] == [expected]
        open_socket.assert_not_called()
    finally:
        release_lookup.set()
        for thread in resolvers:
            thread.join(2)
            assert not thread.is_alive()
    open_socket.assert_not_called()


def test_dns_failure_is_logged_as_transport_failure_without_open_socket(caplog, monkeypatch):
    caplog.set_level("INFO", logger="aiw.llm")
    steps = own_connect("http://invalid dns name.invalid", time.monotonic() + 100)
    def failed_lookup(*_args, **_kwargs):
        raise socket.gaierror(socket.EAI_NONAME, "DNS-ERROR-PRIVATE-MARKER")

    monkeypatch.setattr(socket, "getaddrinfo", failed_lookup)
    open_socket = Mock(side_effect=AssertionError("DNS failure must not open a data socket"))
    monkeypatch.setattr(socket, "socket", open_socket)
    assert steps.send(body()) == TransportError("DNSResolutionError")
    assert [(row.status, row.transport_error) for row in steps.records()] == [(None, "DNSResolutionError")]
    (row,) = call_lines(caplog, "steps_judge_call")
    assert row["transport_error"] == "DNSResolutionError"
    assert row["connect_ms"] is None and row["first_byte_ms"] is None
    assert "DNS-ERROR-PRIVATE-MARKER" not in caplog.text
    open_socket.assert_not_called()


def test_resolved_local_address_connects_and_closes(monkeypatch):
    monkeypatch.setattr(steps_transport, "MIN_CALL_SECONDS", 0.0)
    finished = threading.Event()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(2)

        def serve():
            with listener.accept()[0] as peer:
                peer.settimeout(2)
                request = peer.makefile("rb")
                with request:
                    assert request.readline().startswith(b"POST ")
                    headers = {}
                    while (line := request.readline()) != b"\r\n":
                        key, _, value = line.partition(b":")
                        headers[key.lower()] = value.strip()
                    request.read(int(headers[b"content-length"]))
                    peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
                    assert peer.recv(1) == b""
                    finished.set()

        with ThreadPoolExecutor(max_workers=1) as pool:
            serving = pool.submit(serve)
            steps = own_connect(f"http://localhost:{listener.getsockname()[1]}", time.monotonic() + 2)
            assert steps.send(body()).status == 200
            serving.result(timeout=2)
    assert finished.is_set()
