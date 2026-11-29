"""Loopback candidate API fixture used by the workspace-load tests."""
import json
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Condition, Thread
from uuid import uuid4

import pytest


@pytest.fixture
def workspace_server():
    participants = [
        {"session_id": str(uuid4()), "token": f"private-token-{i}", "artifact_id": str(uuid4()),
         "save_contents": ["private draft A", "private draft B"]}
        for i in range(3)
    ]
    seen = Counter()
    lock = Condition()
    state = {"reject_save": False, "fail_job": False, "poll_delay": 0, "saved_before_submit": []}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.respond()

        def do_POST(self):
            self.respond()

        def respond(self):
            state.setdefault("request_ids", set()).add(self.headers.get("X-Request-Id"))
            token = self.headers.get("Authorization", "").removeprefix("Bearer ")
            participant = next((p for p in participants if p["token"] == token), None)
            status, body = 200, {}
            if self.path == "/v1/meta/ready":
                body = {"status": "ok"}
            elif participant is None:
                status = 401
            else:
                root = f"/v1/sessions/{participant['session_id']}"
                with lock:
                    seen[(token, self.command, self.path.rsplit("/", 1)[-1])] += 1
                    if self.path.endswith("/workspace/conversation"):
                        lock.notify_all()
                    if self.path == root:
                        body = {"id": participant["session_id"], "status": "active"}
                    elif self.path == f"{root}/workspace/progress":
                        if state.get("drop_progress"):
                            self.close_connection = True
                            return
                        body = {"deliverables": [{"selected_artifact_id": participant["artifact_id"]}]}
                        if state.get("poll_error"):
                            status, body = 503, {"error_code": state["poll_error"]}
                    elif self.path.endswith("/workspace/conversation") and state.get("conversation_error"):
                        status, body = 409, {"error_code": "conflict", "detail": "candidate_workspace_conversation_malformed"}
                    elif self.path.endswith("/workspace/messages"):
                        self.rfile.read(int(self.headers["Content-Length"]))
                        status, body = 201, {"message_id": str(uuid4())}
                    elif self.path.endswith("/workspace/assistant/turn"):
                        polls_before_turn = seen[(token, "GET", "conversation")]
                        self.rfile.read(int(self.headers["Content-Length"]))
                        status = 201
                        if state.get("turn_error"):
                            status, body = state.get("turn_status", 409), {"error_code": state["turn_error"]}
                    elif self.path.endswith(f"/workspace/artifacts/{participant['artifact_id']}"):
                        body = {"format": "text", "latest_revision": {"revision_id": str(uuid4()),
                                "content_hash": "a" * 64, "content": ""}}
                    elif self.path.endswith("/revisions"):
                        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                        assert data["base_content_hash"] == "a" * 64
                        assert data["content"] in participant["save_contents"]
                        status = 409 if state["reject_save"] and participant == participants[0] else 201
                    elif self.path.endswith("/score-preflight"):
                        body = {"status": "ready"}
                    elif self.path.endswith("/submit"):
                        state["saved_before_submit"].append(sum(
                            count for (_token, method, step), count in seen.items()
                            if method == "POST" and step == "revisions"
                        ))
                        body = {"score_job_id": participant["session_id"]}
                    elif self.path == f"/v1/jobs/{participant['session_id']}":
                        body = {"status": "failed_permanent" if state["fail_job"] else "completed"}
                    elif self.path not in {f"{root}/workspace/artifacts", f"{root}/workspace/conversation"}:
                        status = 404
            if self.path.startswith("/v1/jobs/"):
                time.sleep(state["poll_delay"])
            if self.path.endswith("/workspace/assistant/turn"):
                if target := state.get("turn_poll_target"):
                    with lock:
                        polled = lock.wait_for(
                            lambda: seen[(token, "GET", "conversation")] >= polls_before_turn + target,
                            timeout=10,
                        )
                        state.setdefault("turns_polled", Counter())[token] += int(polled)
                else:
                    time.sleep(state.get("turn_delay", 0))
            encoded = json.dumps(body).encode()
            conditional = state.get("conditional") and self.path.endswith("/workspace/conversation")
            etag = f'"{token}"'
            if conditional and self.headers.get("If-None-Match") == etag:
                status, encoded = 304, b""
                state["cache_hits"] = state.get("cache_hits", 0) + 1
            self.send_response(status)
            if conditional:
                self.send_header("ETag", etag)
            if self.path.endswith("/workspace/assistant/turn"):
                self.send_header("X-Scale-Model-Delay-Ms", str(state.get("recorded_delay", state.get("turn_delay", 0)) * 1000))
                self.send_header("X-Scale-Model-Calls", "2")
                self.send_header("X-Scale-Turn-Deadline-Ms", "275000")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_args):
            pass

    class Server(ThreadingHTTPServer):
        request_queue_size = 128

    server = Server(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", participants, seen, state
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
