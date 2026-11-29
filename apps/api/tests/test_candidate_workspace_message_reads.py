from datetime import datetime, timezone
from uuid import uuid4

from app.repositories.store import store
from helpers import create_frozen_session


def test_stored_change_request_metadata_survives_workspace_reads(client, candidate_headers):
    session_id = str(create_frozen_session(status="active").id)
    message_id = str(uuid4())
    metadata = {"interaction_type": "change_request"}
    store.append_candidate_workspace_message(
        session_id=session_id,
        message_id=message_id,
        role="candidate",
        body="Earlier draft",
        metadata=metadata,
        created_by_actor="candidate",
        created_at=datetime.now(timezone.utc),
        event_payload=metadata,
    )

    url = f"/v1/sessions/{session_id}/workspace"
    messages = client.get(f"{url}/messages", headers=candidate_headers)
    assert messages.status_code == 200, messages.text
    [message] = messages.json()["items"]
    assert message["message_id"] == message_id
    assert message["metadata"] == metadata

    conversation = client.get(f"{url}/conversation", headers=candidate_headers)
    assert conversation.status_code == 200, conversation.text
    [item] = conversation.json()["items"]
    assert item["kind"] == "message"
    assert item["message"]["message_id"] == message_id
    assert item["message"]["metadata"] == metadata
