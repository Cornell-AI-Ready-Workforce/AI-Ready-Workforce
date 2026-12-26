from datetime import datetime, timezone

import pytest

from research_export_helpers import export_job, research_export_storage as research_export_storage
from test_ws19_research_exports import _seed_attempt_pair

pytestmark = pytest.mark.usefixtures("research_export_storage")


@pytest.mark.parametrize("kind", ["raw", "derived"])
def test_export_reads_one_batch_of_sessions(client, admin_headers, monkeypatch, kind):
    from app.services import research_exports

    run, _ = _seed_attempt_pair(client, admin_headers, session_count=3)
    monkeypatch.setattr(research_exports, "_generated_at", lambda: datetime(2026, 9, 6, tzinfo=timezone.utc))
    path = f"/v1/assessment-runs/{run['id']}/research-export/{kind}"
    expected = export_job(client, path, headers=admin_headers).content
    batches = []
    session_rows, sessions = research_exports._session_rows, research_exports._sessions
    monkeypatch.setattr(research_exports, "_session_rows", lambda db, **kwargs: (
        batches.append(len(kwargs["session_ids"])), session_rows(db, **kwargs))[1])
    monkeypatch.setattr(research_exports, "_sessions", lambda db, **kwargs: (
        batches.append(len(kwargs["session_ids"])), sessions(db, **kwargs))[1])
    monkeypatch.setattr(research_exports, "_SESSION_BATCH", 1)
    assert export_job(client, path, headers=admin_headers).content == expected
    assert max(batches) == 1
