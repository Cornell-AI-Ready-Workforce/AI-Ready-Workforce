"""Assistant tools on output_html_v1 and source_html_v1 files: creation, refusal fields, size and source reads."""

import time
from unittest.mock import patch

import pytest

from app.content.formats.output_html_v1 import shared_parses
from app.content.formats.refusals import output_refusal_fields
from app.core import output_html
from app.core.output_html import canonicalize_output
from app.core.source_html import extract_source_text, render_source_text
from app.services.ai_assistant_tools import AssistantToolError, ai_assistant_host
from app.services.candidate_workspace import workspace_service
from html_format_helpers import (
    DOCUMENT, OUTPUT_PROFILES, SOURCE, canonical_template, output_session, stamped_source_metadata,
)
from workspace_helpers import complete_workspace_changeset


def _compile(session_id, tool, files):
    return ai_assistant_host.compile_changeset_tool_call(session_id=session_id, tool_name=tool, arguments={
        "summary": "Edit", "rationale": "Requested", "changes" if tool == "edit" else "files": files})


def _apply(session_id, compiled):
    complete_workspace_changeset(session_id=session_id, summary=compiled.summary, rationale=compiled.rationale,
                                 operations=list(compiled.operations))


def _latest(session_id, path):
    return next(artifact for artifact in workspace_service.list_artifacts(session_id)
                if artifact["latest_revision"]["metadata"].get("path") == path)


@pytest.mark.parametrize(("path", "profile"), [
    *((f"outputs/{slot}.html", profile) for slot, profile in OUTPUT_PROFILES.items()),
    ("outputs/notes.html", "document"),
])
def test_an_empty_write_in_an_output_session_starts_from_the_matching_slot_template(path, profile):
    session_id = output_session(seed=False)
    _apply(session_id, _compile(session_id, "write", [{"path": path, "content": ""}]))
    created = _latest(session_id, path)
    assert created["artifact_type"] == "html"
    assert created["latest_revision"]["metadata"]["content_mode"] == created["latest_revision"]["format"] == "output_html_v1"
    assert created["latest_revision"]["content"] == canonical_template(profile)


def test_supplied_content_in_an_output_session_is_checked_and_other_sessions_write_text():
    from workspace_turn_helpers import _session

    session_id = output_session(seed=False)
    invalid = DOCUMENT.replace('<p data-id="p1">', '<p data-id="p1" style="color:red">')
    for path in ("outputs/plan.html", "outputs/notes.html"):
        with pytest.raises(AssistantToolError, match="output_contract_violation:color_literal; element_id=p1"):
            _compile(session_id, "write", [{"path": path, "content": invalid}])
    with pytest.raises(AssistantToolError, match="output_artifact_type"):
        _compile(session_id, "write", [{"path": "outputs/notes.html", "content": "", "artifact_type": "md"}])
    created = _compile(session_id, "write", [{"path": "outputs/plan.html", "content": DOCUMENT}]).operations[0]
    assert created["operation_payload"]["content"] == DOCUMENT
    # A session without output slots or a deck deliverable writes a new .html file as text.
    other = _compile(_session(), "write", [{"path": "outputs/notes.html", "content": ""}]).operations[0]
    assert (other["target_artifact_type"], other["operation_payload"]["metadata"]) == ("text", {"path": "outputs/notes.html"})


def test_a_refusal_carries_its_location_and_every_further_violation():
    session_id = output_session(seed=False)
    invalid = DOCUMENT.replace('<h1 data-id="title">', '<h1 data-id="title" style="position:absolute">').replace(
        '<p data-id="p1">', '<p data-id="p1" style="color:red">')
    with pytest.raises(AssistantToolError, match="output_contract_violation:css_overlay; element_id=title") as refused:
        _compile(session_id, "write", [{"path": "outputs/plan.html", "content": invalid}])
    assert output_refusal_fields(refused.value) == {
        "rule": "css_overlay", "element_id": "title", "rule_detail": "position:absolute", "hint": "static",
        "violations": [{"rule": "color_literal", "element_id": "p1", "rule_detail": "color:red", "hint": "var(--doc-fg)"}],
    }
    assert output_refusal_fields(AssistantToolError("stale_base_revision")) == {}


@pytest.mark.parametrize("tool", ["patch", "edit"])
def test_an_output_file_near_1_mb_stays_patchable_and_the_size_guard_refuses_more(tool):
    session_id = output_session(seed=False)
    paragraphs = "".join(f'\n  <p data-id="p{number}">Paragraph {number} of the long plan.</p>'
                         for number in range(2, 16_500))
    body = canonicalize_output(DOCUMENT.replace("\n</main>", paragraphs + "\n</main>")).decode()
    assert 960_000 < len(body.encode()) < 1_048_576
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type="html", title="long.html", content=body, created_by_actor="system",
        metadata={"path": "outputs/long.html", "content_mode": "output_html_v1"})

    def change(old, new):
        entry = {"path": "outputs/long.html", "base_revision_id": artifact["latest_revision_id"]}
        if tool == "patch":
            return [{**entry, "hunks": [{"old_text": old, "new_text": new}]}]
        return [{**entry, "old_text": old, "new_text": new}]

    started, parse = time.monotonic(), output_html._parse
    with patch.object(output_html, "_parse", side_effect=parse) as parses, shared_parses():
        _apply(session_id, _compile(session_id, tool, change(">Paragraph 9000 of", ">Paragraph 9000, revised, of")))
    # One change parses the canonical patched body once for validation, preview and storage, and
    # the stored body once for its preview.
    assert parses.call_count == 2
    assert time.monotonic() - started < 20
    saved = _latest(session_id, "outputs/long.html")["latest_revision"]
    assert ">Paragraph 9000, revised, of the long plan.<" in saved["content"]
    if tool == "patch":
        artifact = _latest(session_id, "outputs/long.html")
        with pytest.raises(AssistantToolError, match="output_contract_violation:file_size; element_id=None"):
            _compile(session_id, tool, change(">Paragraph 2 of", ">" + "Long " * 19_000 + "of"))


@pytest.mark.parametrize("body", [DOCUMENT.replace("Revenue grew", "Revenue fell"),
                                  DOCUMENT.replace("Revenue grew", "Revenue &#102;ell")])
def test_a_change_shares_parses_only_inside_its_scope(body):
    from app.content.formats import canonical_write, output_html_v1
    from app.core.output_html_text import extract_output_text, render_output_markdown

    with patch.object(output_html, "_parse", side_effect=output_html._parse) as parses:
        with shared_parses():
            canonical, _ = canonical_write(body, {"content_mode": "output_html_v1"})
            preview = output_html_v1.markdown(canonical)
            assert canonical_write(canonical, {"content_mode": "output_html_v1"})[0] == canonical
        # The canonical body needs no second parse; another one is read once and then reused.
        assert parses.call_count == (1 if canonical == body else 2)
        assert output_html_v1._scope.get() is None
        output_html_v1.markdown(canonical)
        assert parses.call_count == (2 if canonical == body else 3)
    assert canonical == canonicalize_output(body).decode()
    assert preview == render_output_markdown(extract_output_text(output_html.parse_output(canonical, size_guard=False)))


def test_a_source_reads_as_its_text_and_refuses_assistant_writes():
    session_id = output_session(seed=False)
    source = workspace_service.create_artifact(
        session_id=session_id, artifact_type="html", title="dashboard.html", content=SOURCE, created_by_actor="system",
        status="source", metadata={**stamped_source_metadata(), "path": "sources/dashboard.html"})
    read = ai_assistant_host.handle_tool_call(session_id=session_id, tool_name="read",
                                              arguments={"path": "sources/dashboard.html"},
                                              attached_source_ids=frozenset({source["artifact_id"]}))
    assert read["content"] == render_source_text(extract_source_text(SOURCE))
    assert "<script" not in read["content"] and "truncated" not in read
    entry = {"path": "sources/dashboard.html", "base_revision_id": source["latest_revision_id"]}
    with pytest.raises(AssistantToolError, match="artifact_read_only"):
        _compile(session_id, "patch", [{**entry, "hunks": [{"old_text": "Q3", "new_text": "Q4"}]}])


def test_output_slots_come_from_the_output_materials_and_one_slot_holds_one_profile():
    from app.content.output_slots import OutputDeliverableError, slot_profiles
    from app.repositories.runtime import session_repository

    session_id = output_session(seed=False)
    snapshot = session_repository.get_session(session_id).instrument_snapshot
    assert slot_profiles(snapshot["pack"]["materials"]) == OUTPUT_PROFILES
    _apply(session_id, _compile(session_id, "write", [{"path": "outputs/update.html", "content": ""}]))
    assert _latest(session_id, "outputs/update.html")["latest_revision"]["content"] == canonical_template("email")
    twins = [{"id": slot, "content": canonical_template(profile), "metadata": {
        "candidate_visible": True, "content_mode": "output_html_v1", "deliverable": "plan"}}
        for slot, profile in (("a", "document"), ("b", "email"))]
    with pytest.raises(OutputDeliverableError, match="output_deliverable_profile_conflict:plan"):
        slot_profiles(twins)


@pytest.mark.parametrize("body", [DOCUMENT.encode(), b"<p>Not a document</p>"])
def test_a_shell_html_file_in_an_output_session_is_promoted_as_output_html(body):
    from test_candidate_workspace_change_compilers import _shell_staged_output

    session_id = output_session(seed=False)
    staged = _shell_staged_output(session_id, path="outputs/report.html", content=body)
    entry = [{"path": "outputs/report.html", "staged_output_id": staged["staged_output_id"]}]
    if body != DOCUMENT.encode():
        with pytest.raises(AssistantToolError, match="output_contract_violation:"):
            _compile(session_id, "write", entry)
        return
    with pytest.raises(AssistantToolError, match="output_artifact_type"):
        _compile(session_id, "write", [{**entry[0], "artifact_type": "md"}])
    compiled = _compile(session_id, "write", entry)
    assert compiled.operations[0]["operation_payload"]["metadata"]["content_mode"] == "output_html_v1"
    assert compiled.operations[0]["after_preview"] == "# Recovery plan\n\nRevenue grew 4%."
    _apply(session_id, compiled)
    promoted = _latest(session_id, "outputs/report.html")
    assert (promoted["artifact_type"], promoted["latest_revision"]["format"]) == ("html", "output_html_v1")
    assert promoted["latest_revision"]["content"] == DOCUMENT
    assert workspace_service.get_staged_output(staged["staged_output_id"])["status"] == "promoted"


@pytest.mark.parametrize("tool", ["patch", "edit"])
def test_the_change_set_limit_counts_the_canonical_payload(monkeypatch, tool):
    from app.services import candidate_workspace_change_compilers as compilers

    session_id = output_session(seed=False)
    artifact = workspace_service.create_artifact(
        session_id=session_id, artifact_type="html", title="plan.html", content=DOCUMENT, created_by_actor="system",
        metadata={"path": "outputs/plan.html", "content_mode": "output_html_v1"})
    # Unquoted ids: the canonical body is longer than the patched text.
    new = "".join(f"<p data-id=extra{number}>Line {number}.</p>" for number in range(20))
    entry = {"path": "outputs/plan.html", "base_revision_id": artifact["latest_revision_id"]}
    files = ([{**entry, "hunks": [{"old_text": "\n</main>", "new_text": new + "\n</main>"}]}] if tool == "patch"
             else [{**entry, "old_text": "\n</main>", "new_text": new + "\n</main>"}])
    canonical = _compile(session_id, tool, files).operations[0]["operation_payload"]["content"]
    assert len(canonical) > len(DOCUMENT.replace("\n</main>", new + "\n</main>"))
    monkeypatch.setattr(compilers, "MAX_MUTATION_TOTAL_CONTENT_CHARS", len(canonical) - 1)
    with pytest.raises(AssistantToolError, match="changeset_content_too_large"):
        _compile(session_id, tool, files)


@pytest.mark.parametrize(("tool", "mixed"), [("write", False), ("patch", False), ("write", True), ("patch", True)])
def test_the_change_set_limit_counts_staged_output_html(monkeypatch, tool, mixed):
    from app.services import candidate_workspace_change_compilers as compilers
    from test_candidate_workspace_change_compilers import _shell_staged_output

    session_id = output_session(seed=False)
    staged = _shell_staged_output(session_id, path="outputs/report.html", content=DOCUMENT.encode())
    files = [{"path": "outputs/report.html", "staged_output_id": staged["staged_output_id"]}]
    limit = len(DOCUMENT)
    if mixed:
        notes = workspace_service.create_artifact(
            session_id=session_id, artifact_type="md", title="notes.md", content="Before", created_by_actor="system",
            metadata={"path": "outputs/notes.md"})
        entry = {"path": "outputs/notes.md", "base_revision_id": notes["latest_revision_id"]}
        files.append({**entry, "content": "After"} if tool == "write"
                     else {**entry, "hunks": [{"old_text": "Before", "new_text": "After"}]})
        limit += len("After")
    monkeypatch.setattr(compilers, "MAX_MUTATION_TOTAL_CONTENT_CHARS", limit)
    assert len(_compile(session_id, tool, files).operations) == len(files)
    monkeypatch.setattr(compilers, "MAX_MUTATION_TOTAL_CONTENT_CHARS", limit - 1)
    with pytest.raises(AssistantToolError, match="changeset_content_too_large"):
        _compile(session_id, tool, files)
