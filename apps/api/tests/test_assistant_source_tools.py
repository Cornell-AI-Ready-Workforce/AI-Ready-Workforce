"""Assistant reads of source_html_v1 files return their text projection, never the stored HTML."""

from app.core.source_html import extract_source_text, render_source_text
from app.services.ai_assistant_tools import ai_assistant_host
from app.services.candidate_workspace import workspace_service
from helpers import create_frozen_session
from html_format_helpers import SOURCE, stamped_source_metadata


def test_a_source_reads_as_its_text_at_any_size():
    session_id = str(create_frozen_session(status="active").id)
    source = workspace_service.create_artifact(
        session_id=session_id, artifact_type="html", title="dashboard.html", content=SOURCE, created_by_actor="system",
        status="source", metadata={**stamped_source_metadata(), "path": "sources/dashboard.html"})
    read = ai_assistant_host.handle_tool_call(session_id=session_id, tool_name="read",
                                              arguments={"path": "sources/dashboard.html"},
                                              attached_source_ids=frozenset({source["artifact_id"]}))
    assert read["content"] == render_source_text(extract_source_text(SOURCE))
    assert "<script" not in read["content"] and "truncated" not in read


def test_the_legacy_chat_context_quotes_a_source_by_its_text():
    from app.services.assistant_context import render_visible_workspace_context

    context = render_visible_workspace_context([{
        "title": "dashboard.html", "artifact_type": "html", "status": "source",
        "latest_revision": {"content": SOURCE, "metadata": stamped_source_metadata()}}])
    excerpt = context.split("Source: dashboard.html\n", 1)[1]
    assert excerpt.startswith(render_source_text(extract_source_text(SOURCE))[:500])
    assert "<script" not in context and "<style" not in context
