"""Batch load requests use isolated HTTP connection pools."""

import asyncio
from collections import defaultdict
from uuid import uuid4

import httpx
import pytest

from scripts.workspace_load import run_batch_load


@pytest.mark.parametrize("fail", [False, True])
def test_batch_closes_each_authorization_client(fail, monkeypatch):
    clients = []
    by_authorization = defaultdict(set)
    polled = set()
    closed_at_cancel = []
    ready = asyncio.Event()
    all_polling = asyncio.Event()

    class TrackingClient(httpx.AsyncClient):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(self.respond), **kwargs)
            clients.append(self)

        async def respond(self, request):
            authorization = request.headers.get("Authorization")
            by_authorization[authorization].add(self)
            if request.url.path == "/v1/meta/ready":
                ready.set()
            if request.url.path.endswith("/progress"):
                polled.add(authorization)
                if len(polled) == 2:
                    all_polling.set()
                await all_polling.wait()
                await ready.wait()
                if fail:
                    if authorization == "Bearer first":
                        raise RuntimeError("synthetic driver failure")
                    try:
                        await asyncio.Future()
                    finally:
                        closed_at_cancel.append(self.is_closed)
            return httpx.Response(200, json={})

    monkeypatch.setattr(httpx, "AsyncClient", TrackingClient)
    participants = [{"session_id": str(uuid4()), "token": token} for token in ("first", "second")]
    batch = run_batch_load("http://127.0.0.1", participants, active_seconds=0, launch_seconds=0)
    if fail:
        with pytest.raises(RuntimeError, match="synthetic driver failure"):
            asyncio.run(asyncio.wait_for(batch, timeout=3))
        assert closed_at_cancel == [False]
    else:
        assert asyncio.run(asyncio.wait_for(batch, timeout=3))["completed"] == 2

    assert set(by_authorization) == {None, "Bearer first", "Bearer second"}
    assert all(len(used) == 1 for used in by_authorization.values())
    assert len(clients) == 3
    assert set(clients) == set().union(*by_authorization.values())
    assert all(client.is_closed for client in clients)


def test_batch_rejects_remote_primary_before_entry(monkeypatch):
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: pytest.fail("created client"))
    with pytest.raises(ValueError, match="loopback"):
        asyncio.run(run_batch_load("https://remote.example.test", [{"study_entry": {}}]))


def test_expired_work_window_fails_without_a_turn(monkeypatch):
    client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={}))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(transport=transport, **kwargs))
    report = asyncio.run(run_batch_load("http://localhost", [{"session_id": "s", "token": "t"}],
                                        active_seconds=1e-30, launch_seconds=0))
    assert report["turns"] == []
    assert report["passed"] is False
    assert "missing_measured_assistant_turn" in report["failures"]
