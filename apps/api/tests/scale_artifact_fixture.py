"""Synthetic document and email outputs behind an in-memory HTTP contract."""
from copy import deepcopy
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
from pydantic import ValidationError

from app.content.candidate_workspace_identity import workspace_content_hash
from app.core.output_html_operations import apply_ops
from app.schemas.workspace_output import CandidateWorkspaceOutputTransactionCreate
from html_format_helpers import DOCUMENT, EMAIL


class OutputWorkspace:
    def __init__(self):
        self.session_id, self.job_id = str(uuid4()), str(uuid4())
        self.artifacts, self.saved, self.posts = {}, [], []
        for profile, content in (("document", DOCUMENT), ("email", EMAIL)):
            artifact_id = str(uuid4())
            self.artifacts[profile] = dict(
                artifact_id=artifact_id, artifact_type="html", title=f"{profile}.html", format="output_html_v1",
                profile=profile, latest_revision=dict(revision_id=str(uuid4()), content=content,
                    content_hash=workspace_content_hash(content), metadata={"content_mode": "output_html_v1"}))

    @property
    def row(self):
        return dict(session_id=self.session_id, candidate_id="candidate_1", tenant_id="tenant_a",
                    headers={"Authorization": "Bearer synthetic"})

    def respond(self, request):
        path = request.url.path
        if request.method == "POST":
            self.posts.append(path)
        if path.endswith("/assessment-launch"):
            return httpx.Response(201, json={"session_id": self.session_id, "access_token": "synthetic"})
        if path.endswith("/events"):
            return httpx.Response(202, json={})
        if path.endswith("/progress"):
            return httpx.Response(200, json={"deliverables": [dict(
                key=profile, eligible_artifact_ids=[artifact["artifact_id"]], selected_artifact_id=artifact["artifact_id"])
                for profile, artifact in self.artifacts.items()]})
        if path.endswith("/selection"):
            return httpx.Response(200, json={})
        if path.endswith("/revisions"):
            artifact = next(row for row in self.artifacts.values() if row["artifact_id"] in path)
            try:
                payload = CandidateWorkspaceOutputTransactionCreate.model_validate(json.loads(request.content))
            except ValidationError:
                return httpx.Response(409, json={"detail": "artifact_type_unsupported"})
            revision = artifact["latest_revision"]
            assert str(payload.base_revision_id) == revision["revision_id"]
            content = apply_ops(revision["content"], [op.model_dump() for op in payload.ops]).decode()
            revision.update(content=content, content_hash=workspace_content_hash(content), revision_id=str(uuid4()))
            self.saved.append((artifact["profile"], deepcopy(payload.model_dump(mode="json"))))
            return httpx.Response(201, json={"artifact": deepcopy(artifact)})
        for artifact in self.artifacts.values():
            if path.endswith("/artifacts/" + artifact["artifact_id"]):
                return httpx.Response(200, json=deepcopy(artifact))
        if path.endswith("/artifacts"):
            return httpx.Response(200, json={"items": list(self.artifacts.values())})
        if path.endswith("/conversation"):
            return httpx.Response(200, json={"items": []})
        if path.endswith("/messages"):
            return httpx.Response(201, json={"message_id": str(uuid4())})
        if path.endswith("/assistant/turn"):
            return httpx.Response(201, json={"kind": "assistant_message"}, headers={
                "X-Scale-Model-Delay-Ms": "0", "X-Scale-Model-Calls": "2", "X-Scale-Turn-Deadline-Ms": "300000"})
        if path.endswith("/score-preflight"):
            return httpx.Response(200, json={"status": "ready"})
        if path.endswith("/submit"):
            return httpx.Response(200, json={"score_job_id": self.job_id})
        if path.endswith("/jobs/" + self.job_id):
            return httpx.Response(200, json={"status": "completed"})
        if path.endswith("/ready"):
            return httpx.Response(200, json={"status": "ok"})
        if path.endswith("/sessions/" + self.session_id):
            return httpx.Response(200, json={"id": self.session_id, "status": "active"})
        raise AssertionError(f"unhandled_synthetic_route:{request.method}:{path}")

    def client(self):
        return httpx.Client(base_url="http://localhost", transport=httpx.MockTransport(self.respond))


def output_session_fixture():
    """A real API session with two editable profile templates; no pilot pack input."""
    from app.repositories.runtime import session_repository
    from html_format_helpers import output_session
    session_id = output_session({"document": "document", "email": "email"},
                                contents={"document": DOCUMENT, "email": EMAIL})
    session = session_repository.get_session(session_id)
    session_repository.save_session(session.model_copy(update={
        "policy": {**session.policy, "direct_edit_capability_version": "1.0"},
    }))
    return SimpleNamespace(session_id=session_id, candidate_id="candidate_1", tenant_id="tenant_a")
