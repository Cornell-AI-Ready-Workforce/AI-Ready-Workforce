"""Candidate saves of output_html_v1 files (output_transaction_v1) and read-only source_html_v1 files."""

from __future__ import annotations

import json
from uuid import UUID, uuid4

import pytest

from app.core.deck_html import flatten_text
from app.core.output_html import canonicalize_output, parse_output
from app.repositories.runtime import session_repository
from app.services.candidate_workspace import workspace_service
from helpers import create_frozen_session
from html_format_helpers import DECK, DOCUMENT, SOURCE, stamped_source_metadata
from output_html_helpers import doc


def _session() -> str:
    return str(create_frozen_session(status="active", policy={
        "raw_content_opt_in": False, "direct_edit_capability_version": "1.0",
        "assistant_mode": "assessment_ai_assisted",
    }).id)


def _artifact(session_id: str, content: str = DECK, *, mode: str = "output_html_v1", status: str = "active") -> dict:
    metadata = stamped_source_metadata(content) if mode == "source_html_v1" else {"content_mode": mode}
    return workspace_service.create_artifact(
        session_id=session_id, artifact_type="html", title="file.html", content=content, created_by_actor="system",
        status=status, metadata={**metadata, "path": "outputs/file.html"})


@pytest.fixture
def saved_deck(client):
    return _artifact(_session())


def save(client, headers, artifact, ops, **extra):
    return client.post(
        f"/v1/sessions/{artifact['session_id']}/workspace/artifacts/{artifact['artifact_id']}/revisions",
        headers=headers, json={"schema_version": "output_transaction_v1",
                               "base_revision_id": artifact["latest_revision_id"], "ops": ops, **extra})


def _element(content: str, element_id: str):
    return parse_output(content).xpath(f'//*[@data-id="{element_id}"]')


def test_output_transaction_applies_every_op_and_emits_content_free_evidence(client, candidate_headers, saved_deck):
    ops = [
        {"kind": "set_text", "id": "s1-title", "expected_text": "Q3 review", "html": "Private <em>plan</em>"},
        {"kind": "set_font", "id": "s1-title", "family": "Georgia, serif", "size": 28, "weight": 700},
        {"kind": "insert_sibling", "after_id": "s2-b1", "id": "s2-b2", "html": "Private next step"},
        {"kind": "delete_element", "id": "s2-b1"},
        {"kind": "insert_row", "after_id": "s3-r1", "id": "s3-r2", "cells": [
            {"id": f"s3-r2c{n}", "html": f"Private {n}"} for n in range(1, 5)]},
        {"kind": "delete_row", "id": "s3-r1"},
    ]
    response = save(client, candidate_headers, saved_deck, ops)
    assert response.status_code == 201, response.text
    artifact = response.json()["artifact"]
    revision = artifact["latest_revision"]
    assert (artifact["format"], artifact["format_editable"], artifact["read_only"]) == ("output_html_v1", True, False)
    assert canonicalize_output(revision["content"]).decode() == revision["content"]
    title = _element(revision["content"], "s1-title")[0]
    assert flatten_text(title) == "Private plan"
    assert title.get("style") == "font-family:Georgia, serif;font-size:28px;font-weight:700"
    assert not _element(revision["content"], "s2-b1") and not _element(revision["content"], "s3-r1")
    assert flatten_text(_element(revision["content"], "s3-r2c4")[0]) == "Private 4"
    payload = next(event["payload"] for event in session_repository.list_events(saved_deck["session_id"])
                   if event["event_type"] == "artifact_revision_saved")
    assert payload["format"] == "output_html_v1"
    assert payload["op_kinds"] == [op["kind"] for op in ops]
    assert payload["element_ids"] == ["s1-title", "s2-b2", "s2-b1", "s3-r2", "s3-r1", "s3-r2c1", "s3-r2c2",
                                      "s3-r2c3", "s3-r2c4"]
    assert "Private" not in json.dumps(payload)


@pytest.mark.parametrize(("op", "rule", "element_id", "rule_detail", "hint"), [
    ({"kind": "set_text", "id": "s1-title", "expected_text": "stale", "html": "Edit"}, "expected_text", "s1-title",
     None, None),
    ({"kind": "set_font", "id": "s1-title", "family": "inherit"}, "font_style", "s1-title", "family",
     "Georgia, serif"),
    ({"kind": "set_text", "id": "s9", "expected_text": "", "html": "Edit"}, "unknown_element", None, None, None),
    ({"kind": "delete_element", "id": "s1-title"}, "sibling_target", "s1-title", "h1", "p, li, blockquote"),
    # A slide heading is depth 5, so 252 spans nest past the parser limit that a stored file must read back.
    ({"kind": "set_text", "id": "s1-title", "expected_text": "Q3 review",
      "html": "<span>" * 252 + "x" + "</span>" * 252}, "inline_markup", "s1-title", None, None),
])
def test_output_refusal_is_atomic_and_names_rule_and_location(client, candidate_headers, saved_deck, op, rule,
                                                              element_id, rule_detail, hint):
    response = save(client, candidate_headers, saved_deck, [op])
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["error_code"] == "output_html_invalid" and body["rule"] == rule
    assert body["detail"] == body["error_detail"] == f"output_html_invalid:{rule}"
    assert (body["element_id"], body["op_kind"], body["rule_detail"], body["hint"]) == (
        element_id, op["kind"], rule_detail, hint)
    assert body["request_id"] == response.headers["x-request-id"]
    assert workspace_service.get_artifact(saved_deck["artifact_id"])["latest_revision_id"] == saved_deck["latest_revision_id"]
    assert not any(event["event_type"] == "artifact_revision_saved"
                   for event in session_repository.list_events(saved_deck["session_id"]))


def test_candidate_save_still_refuses_a_nested_list(client, candidate_headers):
    artifact = _artifact(_session(), doc('<ul><li data-id="outer">Outer</li></ul>'))
    response = save(client, candidate_headers, artifact, [{
        'kind': 'set_text', 'id': 'outer', 'expected_text': 'Outer',
        'html': 'Outer<ul><li data-id="inner">Inner</li></ul>',
    }])
    assert response.status_code == 409, response.text
    assert response.json()['rule'] == 'inline_markup'
    assert response.json()['element_id'] == 'outer'
    assert workspace_service.get_artifact(artifact['artifact_id'])['latest_revision_id'] == artifact['latest_revision_id']


def test_output_stale_base_replay_and_no_op_follow_the_deck_shapes(client, candidate_headers, saved_deck):
    ops = [{"kind": "set_text", "id": "s1-title", "expected_text": "Q3 review", "html": "Plan"}]
    client_save_id = str(uuid4())
    first = save(client, candidate_headers, saved_deck, ops, client_save_id=client_save_id)
    assert first.status_code == 201, first.text
    replay = save(client, candidate_headers, saved_deck, ops, client_save_id=client_save_id)
    assert replay.status_code == 201 and replay.json() == first.json()
    stale = save(client, candidate_headers, saved_deck, ops)
    assert stale.status_code == 409 and stale.json()["error_code"] == "stale_base_revision"
    assert stale.json()["current_revision"]["revision_id"] == first.json()["artifact"]["latest_revision_id"]
    assert stale.json()["current_revision"]["format"] == "output_html_v1"
    conflict = next(event for event in session_repository.list_events(saved_deck["session_id"])
                    if event["event_type"] == "artifact_save_conflicted")
    assert str(UUID(conflict["payload"]["attempted_base_revision_id"])) == saved_deck["latest_revision_id"]
    changed = save(client, candidate_headers, saved_deck, [{**ops[0], "html": "Other"}], client_save_id=client_save_id)
    assert changed.status_code == 409 and changed.json()["detail"] == "client_save_id_conflict"
    unchanged = save(client, candidate_headers, first.json()["artifact"], [
        {"kind": "set_text", "id": "s1-title", "expected_text": "Plan", "html": "Plan"}])
    assert unchanged.status_code == 409 and unchanged.json()["detail"] == "artifact_content_unchanged"


@pytest.mark.parametrize("extra", [
    {"ops": [{"kind": "delete_element", "id": "s2-b1"}] * 201},
    {"ops": []},
    {"schema_version": "output_transaction_v2"},
    {"ops": [{"kind": "set_font", "id": "s1-title"}]},
    {"ops": [{"kind": "set_font", "id": "s1-title", "size": 9}]},
    {"ops": [{"kind": "set_font", "id": "s1-title", "weight": 450}]},
    {"ops": [{"kind": "set_font", "id": "s1-title", "size": True}]},
    {"ops": [{"kind": "insert_row", "after_id": "s3-r1", "id": "s3-r2", "cells": [{"id": "c", "html": "x", "x": 1}]}]},
    {"ops": [{"kind": "insert_sibling", "after_id": "s2-b1", "new_id": "s2-b2", "html": "Deck field name"}]},
])
def test_output_transaction_request_bounds(client, candidate_headers, saved_deck, extra):
    extra = dict(extra)
    ops = extra.pop("ops", [{"kind": "delete_element", "id": "s2-b1"}])
    response = save(client, candidate_headers, saved_deck, ops, **extra)
    assert response.status_code == 422, response.text


def test_output_files_take_only_output_transactions(client, candidate_headers, saved_deck):
    latest = saved_deck["latest_revision"]
    url = f"/v1/sessions/{saved_deck['session_id']}/workspace/artifacts/{saved_deck['artifact_id']}/revisions"
    text = client.post(url, headers=candidate_headers, json={
        "base_revision_id": latest["revision_id"], "base_content_hash": latest["content_hash"],
        "content": latest["content"].replace("Q3 review", "Edited"), "client_save_id": str(uuid4())})
    assert text.status_code == 409 and text.json()["detail"] == "artifact_type_unsupported"
    deck_ops = client.post(url, headers=candidate_headers, json={
        "base_revision_id": latest["revision_id"],
        "ops": [{"kind": "set_text", "id": "s1-title", "html": "Edited", "expected_text": "Q3 review"}]})
    assert deck_ops.status_code == 409 and deck_ops.json()["detail"] == "artifact_content_type_unsupported"


def test_output_restore_validates_and_keeps_the_format(client, candidate_headers, saved_deck):
    first = save(client, candidate_headers, saved_deck, [
        {"kind": "set_text", "id": "s1-title", "expected_text": "Q3 review", "html": "Plan"}]).json()["artifact"]
    latest = first["latest_revision"]
    restored = client.post(
        f"/v1/sessions/{saved_deck['session_id']}/workspace/artifacts/{saved_deck['artifact_id']}/revisions/"
        f"{saved_deck['latest_revision_id']}/restore", headers=candidate_headers, json={
            "base_revision_id": latest["revision_id"], "base_content_hash": latest["content_hash"],
            "client_save_id": str(uuid4())})
    assert restored.status_code == 201, restored.text
    assert restored.json()["artifact"]["latest_revision"]["content"] == DECK
    assert restored.json()["artifact"]["format"] == "output_html_v1"


@pytest.mark.parametrize("status", ["source", "active"])
def test_sources_are_read_only_for_saves_and_restores_whatever_their_status(client, candidate_headers, status):
    artifact = _artifact(_session(), SOURCE, mode="source_html_v1", status=status)
    listed = client.get(f"/v1/sessions/{artifact['session_id']}/workspace/artifacts", headers=candidate_headers)
    item = listed.json()["items"][0]
    assert (item["format"], item["format_editable"], item["read_only"]) == ("source_html_v1", False, True)
    latest = artifact["latest_revision"]
    url = f"/v1/sessions/{artifact['session_id']}/workspace/artifacts/{artifact['artifact_id']}/revisions"
    for body in ({"content": SOURCE + " ", "base_content_hash": latest["content_hash"], "client_save_id": str(uuid4())},
                 {"schema_version": "output_transaction_v1",
                  "ops": [{"kind": "set_text", "id": "x", "expected_text": "", "html": "y"}]}):
        response = client.post(url, headers=candidate_headers, json={"base_revision_id": latest["revision_id"], **body})
        assert response.status_code == 409 and response.json()["detail"] == "artifact_read_only", response.text
    restore = client.post(f"{url}/{latest['revision_id']}/restore", headers=candidate_headers, json={
        "base_revision_id": latest["revision_id"], "base_content_hash": latest["content_hash"],
        "client_save_id": str(uuid4())})
    assert restore.status_code == 409 and restore.json()["detail"] == "artifact_read_only"


def test_output_transaction_rejects_other_tenant(client, saved_deck):
    from app.core.security import issue_access_token
    from app.services.org_directory import ensure_organization

    ensure_organization("tenant_b")
    token = issue_access_token(role="candidate", user_id="candidate_1", tenant_id="tenant_b").access_token
    response = save(client, {"Authorization": f"Bearer {token}"}, saved_deck, [
        {"kind": "set_text", "id": "s1-title", "expected_text": "Q3 review", "html": "Other tenant"}])
    assert response.status_code == 404, response.text
    assert workspace_service.get_artifact(saved_deck["artifact_id"])["latest_revision_id"] == saved_deck["latest_revision_id"]


def test_internal_appends_keep_the_output_marker_and_refuse_sources():
    from app.core.workspace_errors import WorkspacePermissionError

    session_id = _session()
    output = _artifact(session_id, DOCUMENT)
    appended = workspace_service.append_revision(
        artifact_id=output["artifact_id"], base_revision_id=output["latest_revision_id"],
        content=DOCUMENT.replace("Recovery plan", "Plan v2"), created_by_actor="system", metadata={"path": "x.html"})
    assert appended["latest_revision"]["metadata"]["content_mode"] == "output_html_v1"
    assert appended["latest_revision"]["format"] == "output_html_v1"
    source = _artifact(session_id, SOURCE, mode="source_html_v1")
    with pytest.raises(WorkspacePermissionError, match="artifact_read_only"):
        workspace_service.append_revision(
            artifact_id=source["artifact_id"], base_revision_id=source["latest_revision_id"],
            content=SOURCE, created_by_actor="system")
