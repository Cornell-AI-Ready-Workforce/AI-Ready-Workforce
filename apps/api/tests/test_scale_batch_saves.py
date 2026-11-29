"""Preparation, active saves and another run must all write actual revisions."""

import asyncio
from collections import Counter
from copy import deepcopy
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.content.candidate_workspace_identity import workspace_content_hash
from app.core.output_html_operations import apply_ops
from html_format_helpers import DOCUMENT, EMAIL
from scripts import workspace_load


@pytest.mark.parametrize("format_id,profile", [
    ("text", None), ("csv", None), ("json", None), ("html_text", None),
    ("output_html_v1", "document"), ("output_html_v1", "email"),
])
@pytest.mark.parametrize("launch", [False, True])
def test_batch_saves_change_content_across_preparation_and_repeated_runs(monkeypatch, format_id, profile, launch):
    content = (
        {"document": DOCUMENT, "email": EMAIL}[profile] if profile else "before")
    artifact_id, session_id = str(uuid4()), str(uuid4())
    artifact = dict(format=format_id, latest_revision=dict(content=content, revision_id=str(uuid4()),
                    content_hash=workspace_content_hash(content)))
    edits, clock, seen, stop_after = [], [0.0], Counter(), [0]

    def respond(request):
        route = request.url.path.rsplit("/", 1)[-1]
        seen[request.method, route] += 1
        if route == "assessment-launch":
            return httpx.Response(201, json=dict(session_id=session_id, access_token="synthetic"))
        if route == "progress":
            return httpx.Response(200, json={"deliverables": [dict(key="plan", eligible_artifact_ids=[artifact_id])]})
        if route == artifact_id:
            return httpx.Response(200, json=deepcopy(artifact))
        if route == "revisions":
            payload = json.loads(request.content)
            before = deepcopy(artifact["latest_revision"]["content"])
            if format_id == "output_html_v1":
                after = apply_ops(before, payload["ops"]).decode()
            else:
                after = payload["content"]
            assert after != before, "the real revisions route refuses unchanged content"
            edits.append((before, after))
            artifact["latest_revision"].update(content=after, revision_id=str(uuid4()), content_hash=workspace_content_hash(after))
            if seen["POST", route] >= stop_after[0]:
                clock[0] = 1
            return httpx.Response(201, json={})
        if route == "messages":
            return httpx.Response(201, json={"message_id": str(uuid4())})
        if route == "turn":
            return httpx.Response(201, json={"kind": "assistant_message"}, headers={
                "X-Scale-Model-Delay-Ms": "0", "X-Scale-Model-Calls": "2", "X-Scale-Turn-Deadline-Ms": "275000"})
        return httpx.Response(202 if route == "events" else 200, json={"items": []})

    original = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(respond), **kwargs))
    monkeypatch.setattr(workspace_load, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    participant = dict(session_id=session_id, token="synthetic", artifact_id=artifact_id, save_contents=["edit A", "edit B"])
    if launch:
        participant["launch_token"] = "synthetic"
    for _ in range(2):
        clock[0] = 0
        stop_after[0] = seen["POST", "revisions"] + (2 if launch else 1)
        report = asyncio.run(asyncio.wait_for(workspace_load.run_batch_load(
            "http://localhost", [participant], active_seconds=.01, launch_seconds=0,
            max_p95_ms=60_000, turn_overhead_ms=60_000,
        ), timeout=2))
        assert not report["errors_by_route"]
        assert report["active_completed"] == 1
    assert len(edits) >= (4 if launch else 2)
