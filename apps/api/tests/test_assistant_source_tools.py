"""Assistant reads of source_html_v1 files return their text projection, never the stored HTML."""

from app.core.source_html import extract_source_text, render_source_text
from html_format_helpers import SOURCE, stamped_source_metadata


def test_the_legacy_chat_context_quotes_a_source_by_its_text():
    from app.services.assistant_context import render_visible_workspace_context

    context = render_visible_workspace_context([{
        "title": "dashboard.html", "artifact_type": "html", "status": "source",
        "latest_revision": {"content": SOURCE, "metadata": stamped_source_metadata()}}])
    excerpt = context.split("Source: dashboard.html\n", 1)[1]
    assert excerpt.startswith(render_source_text(extract_source_text(SOURCE))[:500])
    assert "<script" not in context and "<style" not in context
