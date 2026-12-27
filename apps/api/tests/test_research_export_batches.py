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


def test_raw_batches_share_the_run_snapshot(client, admin_headers, monkeypatch):
    from uuid import UUID

    from app.db.session import SessionLocal
    from app.models.sessions import SessionModel
    from app.services import research_exports

    run, ids = _seed_attempt_pair(client, admin_headers)
    monkeypatch.setattr(research_exports, "_SESSION_BATCH", 1)
    first, second = sorted(ids)
    with SessionLocal.begin() as db:
        for key in ids:
            session = db.get(SessionModel, key)
            session.status = "active"
            session.final_response = None

    submissions = []

    def collect(records):
        if not records.get("submissions"):
            return
        submissions.extend(records["submissions"])
        if len(submissions) == 1:
            # Seeing only the second submission would describe a state that never existed.
            for key in (first, second):
                with SessionLocal.begin() as writer:
                    session = writer.get(SessionModel, key)
                    session.status = "submitted"
                    session.final_response = "submitted"

    with SessionLocal() as db:
        research_exports._write_raw_run(db, collect, run_id=UUID(run["id"]), tenant_id="tenant_a")
    assert [(row["session_id"], row["status"]) for row in submissions] == [(first, "active"), (second, "active")]
