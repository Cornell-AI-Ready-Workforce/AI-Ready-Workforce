"""Stored Stop markers interrupt real gateway I/O and release turn admission."""

import json
import asyncio
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import monotonic
from uuid import UUID

import litellm
import openai
import pytest
from anyio import CapacityLimiter

from app.core.config import get_settings
from app.core.principal_context import PrincipalContext, with_principal
from app.core.security import UserContext
from app.providers.litellm_provider import _default_completion_fn
from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from app.services.candidate_workspace import workspace_service
from app.services.candidate_workspace_assistant_turn import run_candidate_workspace_assistant_turn
from litellm_stream_helpers import record_pumps
from workspace_turn_helpers import _artifact, _patch_arguments, _post_message, _session

REAL_COMPLETION = litellm.completion
STOP_BOUND = 1.5


@pytest.mark.parametrize("phase", ["before_headers", "after_headers"])
@pytest.mark.parametrize("detached", [False, True], ids=["request", "ended_request_scope"])
def test_stop_closes_gateway_and_releases_turn_slot(client, candidate_headers, monkeypatch, phase, detached):
    session_id = _session()
    artifact = _artifact(session_id)
    message_id = _post_message(client, candidate_headers, session_id, "Revise the note.")
    entered, released, peer_closed = (threading.Event() for _ in range(3))
    requests = []

    class Gateway(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            if phase == "after_headers":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b': waiting\n\n')
                self.wfile.flush()
            entered.set()
            self.connection.settimeout(5)
            # Reading the peer's FIN observes transport closure independently of the pump.
            try:
                if self.connection.recv(1) == b"":
                    peer_closed.set()
                    return
            except OSError:
                pass
            released.wait(5)
            try:
                if phase == "before_headers":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                tool = {"index": 0, "id": "late_patch", "type": "function", "function": {
                    "name": "patch", "arguments": json.dumps(_patch_arguments(
                        artifact, "Late write", summary="Late change", rationale="Cancelled request")),
                }}
                for delta, finish in [({"tool_calls": [tool]}, None), ({}, "tool_calls")]:
                    data = {"id": "late", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
                    self.wfile.write(f"data: {json.dumps(data)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except OSError:
                pass
            self.close_connection = True

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    server.daemon_threads = True
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    monkeypatch.setattr(get_settings(), "litellm_base_url", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setattr("litellm.completion", REAL_COMPLETION)
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", _default_completion_fn)
    limiter = CapacityLimiter(1)
    monkeypatch.setattr("app.api.v1.endpoints.candidate_workspace._ASSISTANT_TURN_LIMITER", limiter)
    invalidate_tenant_provider_cache("tenant_a")
    pumps = record_pumps(monkeypatch)
    endpoint = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    try:
        with ThreadPoolExecutor(1) as executor:
            if detached:
                with with_principal(PrincipalContext("tenant_a", "candidate_1", "candidate_session", ("candidate",))):
                    future = executor.submit(copy_context().run, run_candidate_workspace_assistant_turn,
                        session_id=UUID(session_id), request_message_id=message_id,
                        user=UserContext("candidate", "candidate_1", "tenant_a", "tenant-a"))
                # Only copied turn identity and principal survive; the submitting scope has ended.
            else:
                future = executor.submit(client.post, endpoint, headers=candidate_headers,
                                         json={"request_message_id": message_id})
            try:
                assert entered.wait(5)
                assert limiter.borrowed_tokens == (0 if detached else 1)
                started = monotonic()
                stopped = client.post(endpoint + "/cancel", headers=candidate_headers,
                                      json={"request_message_id": message_id})
                assert stopped.status_code == 200, stopped.text
                turn = future.result(STOP_BOUND)
                elapsed = monotonic() - started
                assert elapsed < STOP_BOUND
                if detached:
                    assert turn["kind"] == "cancelled"
                else:
                    assert turn.status_code == 201, turn.text
                    assert turn.json()["kind"] == "cancelled"
                assert limiter.borrowed_tokens == 0
                assert executor.submit(lambda: True).result(STOP_BOUND)
                assert peer_closed.wait(STOP_BOUND)
                for pump in pumps:
                    pump.join(STOP_BOUND)
                assert pumps and not any(pump.is_alive() for pump in pumps)
                print(f"stop phase={phase} detached={detached} slot_release_seconds={elapsed:.4f} bound_seconds={STOP_BOUND}")
            finally:
                released.set()
                # Unblock the baseline so a failed assertion does not leave a test turn running.
                if not future.done():
                    future.result(10)
        assert len(requests) == 1
        assert workspace_service.get_artifact(artifact["artifact_id"])["latest_revision_id"] == artifact["latest_revision_id"]
        assert [row["role"] for row in workspace_service.list_messages(session_id)] == ["candidate"]
        assert not any(event["event_type"] in {"assistant_turn_completed", "assistant_workspace_tool_requested"}
                       for event in session_repository.list_events(session_id))
    finally:
        released.set()
        server.shutdown()
        server.server_close()
        server_thread.join(5)


def test_stop_during_dns_leaves_no_stream_pump(client, candidate_headers, monkeypatch, caplog):
    session_id = _session()
    message_id = _post_message(client, candidate_headers, session_id, "Check the note.")
    entered, release = threading.Event(), threading.Event()
    resolve = socket.getaddrinfo
    resolver_threads, clients, callback_errors = [], [], []
    exception_handler = asyncio.BaseEventLoop.call_exception_handler
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    listener.settimeout(0.2)

    def track_callback_error(loop, context):
        callback_errors.append(context)
        exception_handler(loop, context)

    def owned_client(**kwargs):
        sdk = openai.AsyncOpenAI(**kwargs)
        clients.append(sdk)
        return sdk

    def stalled_resolver(host, *args, **kwargs):
        if host in {"stop-dns.invalid", b"stop-dns.invalid"}:
            resolver_threads.append(threading.current_thread())
            entered.set()
            release.wait(5)
            # A late address would connect to a real listener if the cancelled task survived.
            return resolve("127.0.0.1", *args, **kwargs)
        return resolve(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", stalled_resolver)
    monkeypatch.setattr(asyncio.BaseEventLoop, "call_exception_handler", track_callback_error)
    monkeypatch.setattr("app.providers.litellm_stream.AsyncOpenAI", owned_client)
    for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(get_settings(), "litellm_base_url", f"http://stop-dns.invalid:{listener.getsockname()[1]}/v1")
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", _default_completion_fn)
    invalidate_tenant_provider_cache("tenant_a")
    pumps = record_pumps(monkeypatch)
    endpoint = f"/v1/sessions/{session_id}/workspace/assistant/turn"
    with ThreadPoolExecutor(1) as executor:
        future = executor.submit(client.post, endpoint, headers=candidate_headers,
                                 json={"request_message_id": message_id})
        try:
            assert entered.wait(5)
            started = monotonic()
            deadline = started + STOP_BOUND
            stop = client.post(endpoint + "/cancel", headers=candidate_headers,
                               json={"request_message_id": message_id})
            assert stop.status_code == 200, stop.text
            turn = future.result(max(0, deadline - monotonic()))
            assert turn.status_code == 201 and turn.json()["kind"] == "cancelled"
            for pump in pumps:
                pump.join(max(0, deadline - monotonic()))
            elapsed = monotonic() - started
            assert elapsed < STOP_BOUND and pumps and not any(pump.is_alive() for pump in pumps)
            assert len(clients) == 1 and clients[0].is_closed()
            assert len(resolver_threads) == 1 and resolver_threads[0].is_alive()
            assert "provider call failed" not in caplog.text
            print(f"stop stalled_dns pump_completion_seconds={elapsed:.4f} live_pumps=0 bound_seconds={STOP_BOUND}")
            release.set()
            resolver_threads[0].join(5)
            assert not resolver_threads[0].is_alive()
            with pytest.raises(socket.timeout):
                listener.accept()
            assert callback_errors == []
            assert "Exception in callback" not in caplog.text
            assert [row["role"] for row in workspace_service.list_messages(session_id)] == ["candidate"]
            assert not any(event["event_type"] in {"assistant_turn_completed", "assistant_workspace_tool_requested"}
                           for event in session_repository.list_events(session_id))
        finally:
            release.set()
            future.result(10)
            for pump in pumps:
                pump.join(5)
            for resolver in resolver_threads:
                resolver.join(5)
            listener.close()
