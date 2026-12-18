"""An Assistant turn that breaks the output contract retries, and a final success claim never hides the refusal."""

import json
from uuid import UUID

import pytest

from app.core.config import get_settings
from app.providers.registry import invalidate_tenant_provider_cache
from app.repositories.runtime import session_repository
from app.services.candidate_workspace import workspace_service
from html_format_helpers import DOCUMENT
from workspace_turn_helpers import _session

GENERIC = "The assistant’s change couldn’t be saved. Your files are unchanged. Ask again."
SCOPE = "The assistant’s change edits text outside the part you selected. Ask again about that part only."


@pytest.mark.parametrize("edit", ["inside", "outside", "invalid", "corrected"])
def test_output_write_refusal_replaces_a_success_claim(client, candidate_headers, monkeypatch, edit):
    from test_candidate_workspace_html_context import _element_segment, _item, _output

    session_id = _session()
    artifact = _output(session_id, DOCUMENT, "outputs/plan.html")
    selection = _item(artifact, [_element_segment("p1", "Revenue grew")])
    assert client.post(f"/v1/sessions/{session_id}/workspace/context", headers=candidate_headers,
                       json=selection).status_code == 201
    sent = client.post(f"/v1/sessions/{session_id}/workspace/messages", headers=candidate_headers, json={
        "body": "Revise this.", "metadata": {"context_item_ids": [selection["context_item_id"]]}})
    assert sent.status_code == 201, sent.text
    inside = DOCUMENT.replace("Revenue grew", "Revenue fell")
    first = {"inside": inside, "outside": inside.replace("Recovery plan", "Unrequested title"),
             "invalid": inside.replace('<p data-id="p1">', '<p data-id="p1" style="color:red">'),
             "corrected": inside.replace('<p data-id="p1">', '<p data-id="p1" style="color:red">')}[edit]
    calls = []

    def write(content):
        return {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": f"output-write-{len(calls)}", "type": "function", "function": {"name": "write", "arguments": json.dumps({
                "summary": "Revise", "rationale": "Requested edit", "files": [{
                    "path": "outputs/plan.html", "base_revision_id": artifact["latest_revision_id"],
                    "content": content}]})}}]}}]}

    def completion(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return write(first)
        if edit == "corrected" and len(calls) == 2:
            return write(inside)
        return {"choices": [{"message": {"content": "Done."}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    monkeypatch.setattr(get_settings(), "model_assistant", "gemini/gemini-3.7-flash")
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": sent.json()["message_id"]})
    assert response.status_code == 201, response.text
    saved = workspace_service.get_artifact(artifact["artifact_id"])["latest_revision"]
    if edit in ("inside", "corrected"):
        assert response.json()["changeset"]["status"] == "applied"
        assert saved["content"] == inside and saved["format"] == "output_html_v1"
        return
    assert saved["revision_id"] == artifact["latest_revision_id"]
    assert "output_contract_violation" in json.dumps(calls[1]["messages"])
    assert response.json()["message"]["body"] == (SCOPE if edit == "outside" else GENERIC)
    assert "Done." not in response.text
    assert not any(event["event_type"] == "changeset_created"
                   for event in session_repository.list_events(UUID(session_id)))


@pytest.mark.parametrize("edit", ["contract", "scope"])
def test_output_refusal_names_every_problem_and_one_retry_fixes_them(client, candidate_headers, monkeypatch, edit):
    from test_candidate_workspace_html_context import _element_segment, _item, _output

    session_id = _session()
    artifact = _output(session_id, DOCUMENT, "outputs/plan.html")
    metadata = {}
    if edit == "scope":
        selection = _item(artifact, [_element_segment("p1", "Revenue grew")])
        assert client.post(f"/v1/sessions/{session_id}/workspace/context", headers=candidate_headers,
                           json=selection).status_code == 201
        metadata["context_item_ids"] = [selection["context_item_id"]]
    sent = client.post(f"/v1/sessions/{session_id}/workspace/messages", headers=candidate_headers,
                       json={"body": "Revise the plan.", "metadata": metadata})
    assert sent.status_code == 201, sent.text
    corrected = DOCUMENT.replace("Revenue grew", "Revenue fell")
    refused = (corrected.replace('<h1 data-id="title">', '<h1 data-id="title" style="position:absolute">')
               .replace('<p data-id="p1">', '<p data-id="p1" style="color:red">') if edit == "contract"
               else corrected.replace("Recovery plan", "Other title"))
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        return {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": f"output-retry-{len(calls)}", "type": "function", "function": {"name": "patch", "arguments": json.dumps({
                "summary": "Revise", "rationale": "Requested edit", "files": [{
                    "path": "outputs/plan.html", "base_revision_id": artifact["latest_revision_id"],
                    "hunks": [{"old_text": DOCUMENT, "new_text": refused if len(calls) == 1 else corrected}]}]})}}]}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": sent.json()["message_id"]})
    assert response.status_code == 201, response.text
    assert response.json()["changeset"]["status"] == "applied" and len(calls) == 2
    assert workspace_service.get_artifact(artifact["artifact_id"])["latest_revision"]["content"] == corrected
    refusal = json.loads(calls[1]["messages"][-1]["content"])
    assert refusal["error_code"] == "output_contract_violation"
    assert refusal["message"].startswith("The patch call did not apply: it breaks the output HTML contract.")
    if edit == "scope":
        assert (refusal["rule"], refusal["element_id"], refusal["violations"]) == ("element_scope", None, [])
        assert refusal["refusal_message"] == SCOPE
        return
    assert (refusal["rule"], refusal["element_id"], refusal["rule_detail"], refusal["hint"]) == (
        "css_overlay", "title", "position:absolute", "static")
    assert refusal["violations"] == [
        {"rule": "color_literal", "element_id": "p1", "rule_detail": "color:red", "hint": "var(--doc-fg)"}]
    assert refusal["refusal_message"] == GENERIC


def test_an_assistant_change_parses_each_output_body_once_and_keeps_nothing(client, candidate_headers, monkeypatch):
    from unittest.mock import patch
    from app.content.formats import output_html_v1
    from app.core import output_html
    from test_candidate_workspace_html_context import _output

    session_id = _session()
    artifact = _output(session_id, DOCUMENT, "outputs/plan.html")
    sent = client.post(f"/v1/sessions/{session_id}/workspace/messages", headers=candidate_headers,
                       json={"body": "Revise the plan.", "metadata": {}})
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", lambda **kwargs: {"choices": [
        {"message": {"content": None, "tool_calls": [{"id": "output-once", "type": "function", "function": {
            "name": "patch", "arguments": json.dumps({"summary": "Revise", "rationale": "Requested edit", "files": [{
                "path": "outputs/plan.html", "base_revision_id": artifact["latest_revision_id"],
                "hunks": [{"old_text": "Revenue grew", "new_text": "Revenue fell"}]}]})}}]}}]})
    invalidate_tenant_provider_cache("tenant_a")
    with patch.object(output_html, "_parse", side_effect=output_html._parse) as parses:
        response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                               json={"request_message_id": sent.json()["message_id"]})
    assert response.status_code == 201 and response.json()["changeset"]["status"] == "applied", response.text
    # The patched body once for compilation, preview and storage; the stored body once for its preview.
    assert parses.call_count == 2
    assert output_html_v1._scope.get() is None


def test_a_model_edits_a_near_1_mb_output_with_grep_one_read_and_a_patch(client, candidate_headers, monkeypatch):
    from app.core.output_html import canonicalize_output
    from test_candidate_workspace_html_context import _output

    paragraphs = "".join(f'\n  <p data-id="p{number}">Paragraph {number} of the long plan.</p>' for number in range(2, 16_500))
    body = canonicalize_output(DOCUMENT.replace("\n</main>", paragraphs + "\n</main>")).decode()
    session_id = _session()
    artifact = _output(session_id, body, "outputs/plan.html")
    sent = client.post(f"/v1/sessions/{session_id}/workspace/messages", headers=candidate_headers,
                       json={"body": "Revise paragraph 9000.", "metadata": {}})
    calls = []
    steps = [("grep", {"query": "Paragraph 9000 of", "path_pattern": "outputs/plan.html"}),
             ("read", {"path": "outputs/plan.html"}),
             ("patch", {"summary": "Revise", "rationale": "Requested edit", "files": [{
                 "path": "outputs/plan.html", "base_revision_id": artifact["latest_revision_id"],
                 "hunks": [{"old_text": "Paragraph 9000 of the long plan.", "new_text": "Paragraph 9000, revised."}]}]})]

    def completion(**kwargs):
        calls.append(kwargs)
        name, arguments = steps[len(calls) - 1]
        return {"choices": [{"message": {"content": None, "tool_calls": [{
            "id": f"long-{len(calls)}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": sent.json()["message_id"]})
    assert response.status_code == 201 and response.json()["changeset"]["status"] == "applied", response.text
    grep, read = (json.loads(calls[index]["messages"][-1]["content"]) for index in (1, 2))
    assert [match["line"] for match in grep["matches"]] == ["Paragraph 9000 of the long plan."]
    assert read["truncated"] and read["revision_id"] == artifact["latest_revision_id"]
    assert len(calls) == 3
    saved = workspace_service.get_artifact(artifact["artifact_id"])["latest_revision"]["content"]
    assert saved == body.replace("Paragraph 9000 of the long plan.", "Paragraph 9000, revised.")


@pytest.mark.parametrize("case", ["chart_cell", "invalid_stored_deck"])
def test_a_contract_refusal_during_compilation_is_a_refusal_not_a_failed_turn(client, candidate_headers, monkeypatch, case):
    from sqlalchemy import update
    from app.db.session import SessionLocal
    from app.models.workspace import CandidateWorkspaceArtifactRevisionModel
    from html_format_helpers import filled
    from test_candidate_workspace_context import _deck_artifact
    from test_candidate_workspace_html_context import _output

    session_id = _session()
    if case == "chart_cell":
        body = filled("deck", {"s5-title": "Revenue", "s5-r1c1": "West", "s5-r1c2": "1.2"})
        artifact = _output(session_id, body, "outputs/brief.html")
        old, new, rule = '<td data-id="s5-r1c2">1.2</td>', '<td data-id="s5-r1c2">about 1.2</td>', "chart_value"
    else:
        # A stored deck that today's validator refuses; the model's patch removes the problem.
        artifact = _deck_artifact(session_id)
        body = artifact["latest_revision"]["content"]
        broken = body.replace("</main>", "<script>x()</script></main>")
        with SessionLocal() as db:
            db.execute(update(CandidateWorkspaceArtifactRevisionModel).where(
                CandidateWorkspaceArtifactRevisionModel.revision_id == artifact["latest_revision_id"]).values(content=broken))
            db.commit()
        old, new, rule = "<script>x()</script>", "", "content_model"
    sent = client.post(f"/v1/sessions/{session_id}/workspace/messages", headers=candidate_headers,
                       json={"body": "Revise the file.", "metadata": {}})
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        if len(calls) > 1:
            return {"choices": [{"message": {"content": "Done."}}]}
        return {"choices": [{"message": {"content": None, "tool_calls": [{"id": "refused", "type": "function", "function": {
            "name": "patch", "arguments": json.dumps({"summary": "Revise", "rationale": "Requested edit", "files": [{
                "path": artifact["latest_revision"]["metadata"]["path"], "base_revision_id": artifact["latest_revision_id"],
                "hunks": [{"old_text": old, "new_text": new}]}]})}}]}}]}

    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    invalidate_tenant_provider_cache("tenant_a")
    response = client.post(f"/v1/sessions/{session_id}/workspace/assistant/turn", headers=candidate_headers,
                           json={"request_message_id": sent.json()["message_id"]})
    assert response.status_code == 201, response.text
    refusal = json.loads(calls[1]["messages"][-1]["content"])
    assert refusal["error_code"] == ("output_contract_violation" if case == "chart_cell" else "deck_contract_violation")
    assert rule in refusal["message"] + json.dumps(refusal)
    assert "Done." not in response.json()["message"]["body"]
