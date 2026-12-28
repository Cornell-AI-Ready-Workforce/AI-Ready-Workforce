from contextlib import nullcontext
from errno import ENOSPC
from io import BytesIO
from uuid import uuid4

import pytest

from app.services import research_exports


def test_derived_export_refuses_a_short_record_write(monkeypatch):
    class ShortFile(BytesIO):
        def write(self, data):
            return super().write(data[:-1])

    def write_run(db, write_records, **kwargs):
        write_records({"scores": [{"id": "fixture"}]})
        return []

    monkeypatch.setattr(research_exports, "get_session_for_tenant", lambda _: nullcontext())
    monkeypatch.setattr(research_exports, "_write_derived_run", write_run)
    monkeypatch.setattr(research_exports, "TemporaryFile", lambda **kwargs: ShortFile())
    with pytest.raises(research_exports.ResearchExportUnavailableError, match="archive"):
        research_exports.build_derived_research_export(run_id=uuid4(), tenant_id="tenant_a")


def test_archive_flush_failure_survives_failed_close(monkeypatch):
    failure = OSError(ENOSPC, "flush")

    class FullDisk(BytesIO):
        def flush(self):
            raise failure

        def close(self):
            super().close()
            raise OSError(ENOSPC, "close")

    stream = FullDisk()
    monkeypatch.setattr(research_exports, "NamedTemporaryFile", lambda **kwargs: stream)
    monkeypatch.setattr(research_exports, "get_session_for_tenant", lambda _: nullcontext())
    monkeypatch.setattr(research_exports, "_write_derived_run", lambda *args, **kwargs: [])
    with pytest.raises(research_exports.ResearchExportUnavailableError, match="archive") as error:
        research_exports.build_derived_research_export(run_id=uuid4(), tenant_id="tenant_a")
    assert stream.closed
    assert error.value.__cause__ is failure
