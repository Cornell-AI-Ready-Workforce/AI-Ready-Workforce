"""Employer reports show submitted output_html_v1 deliverables as Markdown and never show sources."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.core.output_html import parse_output
from app.core.output_html_text import extract_output_text, render_output_markdown
from app.repositories.runtime import session_repository
from app.services.candidate_workspace import workspace_service
from helpers import create_frozen_session
from html_format_helpers import DECK, DOCUMENT, EMAIL, SOURCE, stamped_source_metadata


def _markdown(body: str) -> str:
    return render_output_markdown(extract_output_text(parse_output(body)))


@pytest.mark.parametrize(("body", "text"), [(DOCUMENT, "Recovery plan"), (EMAIL, "Numbers attached."),
                                            (DECK, "Q3 review")], ids=["document", "email", "deck"])
def test_report_pins_the_submitted_output_revision_and_clears_purged_content(client, reviewer_headers, body, text):
    from app.core.principal_context import PrincipalContext, with_principal
    from app.repositories.store import store
    from test_admin_policies import _expire_session

    session = create_frozen_session(status="submitted", policy={
        "workspace_runtime": "candidate_workspace", "raw_content_opt_in": True, "retention_ttl_days": 1})
    output = workspace_service.create_artifact(
        session_id=str(session.id), artifact_type="html", title="plan.html", content=body, created_by_actor="system",
        metadata={"content_mode": "output_html_v1", "path": "outputs/plan.html"})
    workspace_service.create_artifact(
        session_id=str(session.id), artifact_type="html", title="dashboard.html", content=SOURCE,
        created_by_actor="system", status="source", metadata={**stamped_source_metadata(), "path": "sources/d.html"})
    submitted = output["latest_revision"]
    session_repository.append_events(session.id, [{"event_type": "session_submitted", "payload": {
        "source": "candidate_submit", "workspace_deliverables": [{
            "deliverable_key": "plan", "artifact_id": output["artifact_id"],
            "revision_id": submitted["revision_id"], "content_hash": submitted["content_hash"]}]}}],
        producer="session_lifecycle")
    # A later draft must not reach the report.
    later = body.replace(text, "Later draft")
    workspace_service.append_revision(artifact_id=output["artifact_id"], base_revision_id=submitted["revision_id"],
                                      content=later, created_by_actor="system")
    assert _markdown(later) != _markdown(body)

    response = client.get(f"/v1/employer/reports/{session.id}", headers=reviewer_headers)
    assert response.status_code == 200, response.text
    deliverables = response.json()["deliverables"]
    assert len(deliverables) == 1, "a source is never an employer deliverable"
    assert deliverables[0]["content_markdown"] == _markdown(body)
    assert (deliverables[0]["content_html"], deliverables[0]["deck_unrenderable"]) == (None, False)
    assert deliverables[0]["raw_content_retained"] is True

    _expire_session(str(session.id))
    with with_principal(PrincipalContext(tenant_id=session.tenant_id, user_id="retention", actor_type="worker",
                                         roles=("admin",))):
        assert store.purge_candidate_workspace_revision_content(
            tenant_id=session.tenant_id, session_id=str(session.id), purged_at=datetime.now(timezone.utc)) == 3
    purged = client.get(f"/v1/employer/reports/{session.id}", headers=reviewer_headers).json()["deliverables"][0]
    assert (purged["content_markdown"], purged["content_json"], purged["content_html"]) == ("", {}, None)
    assert purged["raw_content_retained"] is False
