"""Session event reads of a source quote, per role (H35, which amends H16).

H35: "quote_verified already reaches staff in session event reads and research
exports (schema 1.7), and candidates never see it." Staff are STAFF_ROLES:
admin, hiring_manager and hiring_specialist read the field.
"""

from __future__ import annotations

import pytest

from app.core.security import issue_access_token
from app.services.org_directory import ensure_membership, ensure_user
from test_candidate_workspace_html_context import _add, _item, _session, _source
from html_format_helpers import quote_segment


def _headers(role: str) -> dict[str, str]:
    if role == "candidate":
        user_id = "candidate_1"
    else:
        user_id = f"{role}_1"
        ensure_user(user_id, email=f"{user_id}@fixtures.test")
        ensure_membership(organization_id="tenant_a", user_id=user_id, role=role)
    token = issue_access_token(role=role, user_id=user_id, tenant_id="tenant_a").access_token
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(("role", "keeps_field"), [
    ("candidate", False), ("admin", True), ("hiring_manager", True), ("hiring_specialist", True),
])
def test_context_event_shows_quote_verified_to_staff_only(client, role, keeps_field):
    session_id = _session()
    added = _add(client, _headers("candidate"), session_id, _item(_source(session_id), [quote_segment("Revenue")]))
    assert added.status_code == 201, added.text

    response = client.get(f"/v1/sessions/{session_id}/events", headers=_headers(role),
                          params={"event_type": "context_added_to_chat"})
    assert response.status_code == 200, response.text
    [event] = response.json()["items"]
    if keeps_field:
        assert event["payload"]["quote_verified"] is True
    else:
        assert "quote_verified" not in event["payload"]
