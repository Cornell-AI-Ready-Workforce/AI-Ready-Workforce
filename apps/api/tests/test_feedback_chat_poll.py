from datetime import datetime, timedelta, timezone

from app.db.router import get_session_for_tenant
from app.models.jobs import JobRunModel
from app.repositories.post_submit_poll import post_submit_poll_version
from test_feedback_chat import chat_context, post, reply_job


def test_chat_poll_answers_304_until_the_reply_changes(client, admin_headers, monkeypatch):
    context = chat_context(client, admin_headers, monkeypatch)
    url = f"/v1/sessions/{context['session_id']}/feedback-chat"

    def poll(etag):
        return client.get(url, headers={**context["headers"], "If-None-Match": etag})

    first = client.get(url, headers=context["headers"])
    # The first read stores the opened event after its version, so the next poll reads the body once more.
    opened = poll(first.headers["ETag"])
    assert opened.status_code == 200
    assert poll(opened.headers["ETag"]).status_code == 304

    exchange = post(client, context, "Explain this.").json()
    pending = poll(opened.headers["ETag"])
    assert pending.status_code == 200 and pending.json()["messages"][-1]["status"] == "pending"
    assert poll(pending.headers["ETag"]).status_code == 304

    now = datetime.now(timezone.utc)
    before, after = (post_submit_poll_version(context["session_id"], tenant_id="tenant_a", candidate_id=None,
        endpoint="feedback-chat", pending_reply_cutoff=cutoff) for cutoff in (now - timedelta(hours=1), now + timedelta(hours=1)))
    assert before != after

    with get_session_for_tenant("tenant_a") as db:
        db.get(JobRunModel, reply_job(context, exchange["reply"]["id"]).id).status = "failed_permanent"
        db.commit()
    failed = poll(pending.headers["ETag"])
    assert failed.status_code == 200 and failed.json()["messages"][-1]["status"] == "failed"


def test_chat_poll_invalidates_on_workspace_message_edit(client, admin_headers, monkeypatch):
    from uuid import uuid4

    from app.models.workspace import CandidateWorkspaceMessageModel

    context = chat_context(client, admin_headers, monkeypatch)
    url = f"/v1/sessions/{context['session_id']}/feedback-chat"
    message_id = str(uuid4())
    with get_session_for_tenant("tenant_a") as db:
        db.add(CandidateWorkspaceMessageModel(
            message_id=message_id, tenant_id="tenant_a", session_id=context["session_id"],
            role="candidate", body="first", seq=100, created_by_actor="candidate",
        ))
        db.commit()
    client.get(url, headers=context["headers"])
    etag = client.get(url, headers=context["headers"]).headers["ETag"]
    headers = {**context["headers"], "If-None-Match": etag}
    assert client.get(url, headers=headers).status_code == 304
    with get_session_for_tenant("tenant_a") as db:
        db.get(CandidateWorkspaceMessageModel, message_id).body = "second"
        db.commit()
    changed = client.get(url, headers=headers)
    assert changed.status_code == 200
    assert changed.headers["ETag"] != etag
