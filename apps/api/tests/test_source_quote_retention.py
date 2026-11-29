"""Source quotes are candidate-selected text: retention purges them, and candidates never read quote_verified."""

from __future__ import annotations

import pytest

from app.repositories.runtime import session_repository
from app.services.candidate_workspace import workspace_service
from helpers import create_frozen_session
from html_format_helpers import SOURCE, quote_segment, stamped_source_metadata
from test_admin_policies import _expire_session
from test_candidate_workspace_html_context import _add, _item, _send


def _source_session(**policy) -> tuple[str, dict]:
    session_id = str(create_frozen_session(candidate_id="candidate_1", status="active", policy={
        "raw_content_opt_in": True, "assistant_mode": "assessment_ai_assisted",
        "direct_edit_capability_version": "1.0", **policy}).id)
    source = workspace_service.create_artifact(
        session_id=session_id, artifact_type="html", title="dashboard.html", content=SOURCE, created_by_actor="system",
        status="source", metadata={**stamped_source_metadata(), "path": "sources/dashboard.html"})
    return session_id, source


def _segments(session_id: str) -> dict[str, list]:
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.workspace import CandidateWorkspaceContextItemModel
    from app.services.export_serialization import serialized_row

    with SessionLocal() as db:
        rows = db.execute(select(CandidateWorkspaceContextItemModel).where(
            CandidateWorkspaceContextItemModel.session_id == session_id)).scalars().all()
        return {row.context_item_id: serialized_row(row)["segments"] for row in rows}


def test_retention_purges_pending_removed_and_consumed_quotes_and_proves_it(client, admin_headers,
                                                                            candidate_headers):
    session_id, source = _source_session(retention_ttl_days=1)
    items = {state: _item(source, [quote_segment(quote)])
             for state, quote in (("pending", "Revenue"), ("removed", "Plan"), ("consumed", "$1,234"))}
    for payload in items.values():
        assert _add(client, candidate_headers, session_id, payload).status_code == 201
    removed = client.delete(f"/v1/sessions/{session_id}/workspace/context/{items['removed']['context_item_id']}",
                            headers=candidate_headers)
    assert removed.status_code == 200, removed.text
    _send(client, candidate_headers, session_id, [items["consumed"]["context_item_id"]])
    assert all(segments[0]["quote"] for segments in _segments(session_id).values())

    _expire_session(session_id)
    purge = client.post("/v1/admin/policies/purge-expired", headers=admin_headers, json={})
    assert purge.status_code == 200, purge.text
    proof = next(item for item in purge.json()["proof"] if item["session_id"] == session_id)
    assert proof["context_quotes_purged"] == 3 and proof["post_purge_verified"] is True
    exported = _segments(session_id)
    for state, verified in (("pending", True), ("removed", True), ("consumed", False)):
        segment = items[state]["segments"][0]
        assert exported[items[state]["context_item_id"]] == [
            {"quote": None, "quote_sha256": segment["quote_sha256"], "quote_verified": verified}]
    marker = next(event for event in session_repository.list_events(session_id)
                  if event["event_type"] == "raw_content_purged")
    assert marker["payload"]["cleared"]["context_quotes"] == 3
    assert {"store": "candidate_workspace_context_items", "key": session_id, "field": "segments.quote"} in \
        marker["payload"]["content_stores"]
    again = client.post("/v1/admin/policies/purge-expired", headers=admin_headers, json={})
    assert session_id not in again.json()["purged_session_ids"]


def test_candidates_never_read_quote_verified_but_staff_do(client, admin_headers, candidate_headers):
    session_id, source = _source_session()
    assert _add(client, candidate_headers, session_id, _item(source, [quote_segment("$1,234")])).status_code == 201
    url = f"/v1/sessions/{session_id}/events?event_type=context_added_to_chat"
    candidate = client.get(url, headers=candidate_headers)
    staff = client.get(url, headers=admin_headers)
    assert candidate.status_code == staff.status_code == 200, candidate.text
    assert "quote_verified" not in candidate.json()["items"][0]["payload"]
    assert staff.json()["items"][0]["payload"]["quote_verified"] is False


@pytest.mark.parametrize("segment", [None, 1, "text", []])
def test_context_segments_that_are_not_objects_return_422(client, candidate_headers, segment):
    session_id, source = _source_session()
    response = _add(client, candidate_headers, session_id, _item(source, [segment]))
    assert response.status_code == 422, response.text
