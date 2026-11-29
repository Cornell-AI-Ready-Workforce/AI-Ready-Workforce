# API Changelog: 2026-10-11

Later changes: see [changelog-2026-10-12.md](changelog-2026-10-12.md).

- `Deliverable` adds optional `content_html: string | null`, defaulting to null.
  Employer reports return the submitted canonical HTML for retained `deck_html_v1` revisions.
  Non-deck deliverables, purged revisions, and other producers return null.
  Purged workspace revisions return `raw_content_retained: false`, empty Markdown, and empty JSON.
