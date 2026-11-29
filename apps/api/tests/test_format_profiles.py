"""The profile drawing contract on workspace artifact and revision responses."""

from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import pytest

from app.api.workspace_payloads import artifact_payloads, revision_payloads
from app.content.formats import FormatError
from app.main import app
from app.schemas.workspace import CandidateWorkspaceArtifact, CandidateWorkspaceArtifactRevision
from app.services.candidate_workspace import workspace_service
from format_characterization_helpers import artifact_input, case_input
from helpers import create_frozen_session
from html_format_helpers import DECK, DOCUMENT, EMAIL, SOURCE
from test_source_document_profile import DOCUMENT as DOCUMENT_SOURCE


SOURCE_EMAIL = (Path(__file__).resolve().parents[1] / "fixtures/source_html_v1/schedule-email.html").read_text()
SESSION = {"status": "active", "policy": {"direct_edit_capability_version": "1.0"}}


def _artifact(content, format_id):
    artifact = artifact_input("txt")
    artifact.update(created_by_actor="system", updated_at=artifact["created_at"], artifact_type=format_id)
    artifact["latest_revision"]["content"] = content
    artifact["latest_revision"]["metadata"] = (
        {"content_mode": format_id} if format_id.endswith("_v1") else {})
    return artifact


@pytest.mark.parametrize(("format_id", "content", "profile"), [
    ("document_v1", case_input("document")["content"], "document"),
    ("document_v1", case_input("email")["content"], "email"),
    ("deck_html_v1", case_input("deck")["content"], "deck"),
    ("output_html_v1", DOCUMENT, "document"),
    ("output_html_v1", EMAIL, "email"),
    ("output_html_v1", DECK, "deck"),
    ("source_html_v1", SOURCE_EMAIL, "email"),
    ("source_html_v1", DOCUMENT_SOURCE, "document"),
    ("csv", "name,count\nA,2\n", "spreadsheet"),
    ("workbook", "## Sheet: Summary\nname\tcount\nA\t2", "spreadsheet"),
    ("source_html_v1", SOURCE, None),
    ("text", "Plain text", None),
    ("json", {"name": "A"}, None),
    ("html_text", "<p>Plain HTML</p>", None),
    ("binary", {"encoding": "base64", "data": "AA=="}, None),
    ("purged_unknown", None, None),
])
def test_artifact_and_revision_payloads_carry_the_resolved_profile(format_id, content, profile):
    artifact = _artifact(content, "xlsx" if format_id == "workbook" else format_id)
    if format_id == "html_text":
        artifact["artifact_type"] = "html"
    # Conflicting metadata must not override the body's presentation type.
    artifact["latest_revision"]["metadata"]["presentation_type"] = "document" if profile == "email" else "email"
    original = deepcopy(artifact)
    payload = CandidateWorkspaceArtifact.model_validate(artifact_payloads([artifact], SESSION)[0])
    history = CandidateWorkspaceArtifactRevision.model_validate(
        revision_payloads([artifact["latest_revision"]], artifact, SESSION)[0])
    assert (payload.format, payload.profile) == (format_id, profile)
    assert payload.latest_revision.profile == history.profile == profile
    assert payload.latest_revision.content == history.content == content
    assert artifact == original


@pytest.mark.parametrize(("format_id", "content"), [
    ("output_html_v1", DOCUMENT.replace('data-profile="document"', 'data-profile="unknown"')),
    ("source_html_v1", SOURCE.replace("<html", '<html data-profile="unknown"', 1)),
    ("source_html_v1", SOURCE.replace("<html", '<html data-profile="spreadsheet"', 1)),
    ("source_html_v1", SOURCE.replace("<html", '<html data-profile=""', 1)),
    ("source_html_v1", SOURCE.replace("<html", '<html data-profile', 1)),
])
def test_unknown_html_profiles_are_an_explicit_sanitized_error(format_id, content):
    artifact = _artifact(content, format_id)
    with pytest.raises(FormatError, match="^profile_unknown$"):
        artifact_payloads([artifact], SESSION)


def test_html_profile_comes_from_the_html_element():
    source = SOURCE.replace("<body>", '<body><p data-profile="email">Example</p>')
    source = source.replace("</head>", '<!-- <html data-profile="email"> --></head>')
    artifact = _artifact(source, "source_html_v1")
    assert artifact_payloads([artifact], SESSION)[0]["profile"] is None


@pytest.mark.parametrize(("format_id", "profile"), [
    ("document_v1", None), ("output_html_v1", None), ("source_html_v1", None),
    ("deck_html_v1", "deck"), ("workbook", "spreadsheet"), ("csv", "spreadsheet"),
    ("text", None), ("json", None), ("html_text", None), ("binary", None), ("purged_unknown", None),
])
def test_purged_profiles_use_only_information_the_format_guarantees(format_id, profile):
    artifact = _artifact(None, format_id)
    artifact["latest_revision"]["format"] = format_id
    artifact["latest_revision"]["metadata"]["presentation_type"] = "email"
    item = artifact_payloads([artifact], SESSION)[0]
    assert item["profile"] == item["latest_revision"]["profile"] == profile
    assert revision_payloads([artifact["latest_revision"]], artifact, SESSION)[0]["profile"] == profile


def test_openapi_profiles_are_required_nullable_closed_enums():
    schemas = app.openapi()["components"]["schemas"]
    for name in ("CandidateWorkspaceArtifact", "CandidateWorkspaceArtifactRevision"):
        schema = schemas[name]
        assert "profile" in schema["required"]
        choices = schema["properties"]["profile"]["anyOf"]
        assert choices == [{"type": "string", "enum": ["document", "email", "spreadsheet", "deck"]}, {"type": "null"}]


def test_unknown_source_profile_is_an_http_conflict(client, candidate_headers):
    session_id = str(create_frozen_session(status="active").id)
    workspace_service.create_artifact(
        session_id=session_id, artifact_type="html", title="sources/guide.html",
        content=SOURCE.replace("<html", '<html data-profile="private-unknown"', 1),
        created_by_actor="system", status="source", metadata={"content_mode": "source_html_v1"})
    response = client.get(f"/v1/sessions/{session_id}/workspace/artifacts", headers=candidate_headers)
    assert response.status_code == 409, response.text
    assert response.json()["error_code"] == "profile_unknown"
    assert "private-unknown" not in response.text


def test_profile_survives_http_list_detail_save_history_and_conflict(client, candidate_headers, admin_headers):
    session_id = str(create_frozen_session(status="active", policy={
        "direct_edit_capability_version": "1.0"}).id)
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type="csv", title="outputs/data.csv", content="name,count\nA,2\n",
        created_by_actor="candidate", metadata={"path": "outputs/data.csv"})
    url = f"/v1/sessions/{session_id}/workspace/artifacts"
    artifact_url = f"{url}/{artifact['artifact_id']}"
    for headers in (candidate_headers, admin_headers):
        listed = client.get(url, headers=headers)
        assert listed.status_code == 200, listed.text
        assert listed.json()["items"][0]["profile"] == "spreadsheet"
        detail = client.get(artifact_url, headers=headers)
        assert detail.status_code == 200, detail.text
        assert detail.json()["profile"] == detail.json()["latest_revision"]["profile"] == "spreadsheet"
    body = {"base_revision_id": artifact["latest_revision_id"], "content": "name,count\nA,3\n",
            "base_content_hash": artifact["latest_revision"]["content_hash"], "client_save_id": str(uuid4())}
    saved = client.post(f"{artifact_url}/revisions", headers=candidate_headers, json=body)
    assert saved.status_code == 201, saved.text
    assert saved.json()["artifact"]["profile"] == "spreadsheet"
    history = client.get(f"{artifact_url}/revisions", headers=candidate_headers)
    assert history.status_code == 200, history.text
    assert [row["profile"] for row in history.json()["items"]] == ["spreadsheet", "spreadsheet"]
    stale = client.post(f"{artifact_url}/revisions", headers=candidate_headers,
                        json={**body, "client_save_id": str(uuid4())})
    assert stale.status_code == 409, stale.text
    assert stale.json()["current_revision"]["profile"] == "spreadsheet"
