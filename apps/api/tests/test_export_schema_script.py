import hashlib
import importlib.util
import io
import json
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import httpx
import pytest

from in_memory_research_export import in_memory_research_export
from research_export_readme import EXPORT_README


def _evidence_reader():
    path = Path(__file__).resolve().parents[2] / 'app/tests/support/evidence_readback.py'
    spec = importlib.util.spec_from_file_location('evidence_readback', path)
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    return reader


def _response(body):
    return httpx.Response(200, content=body, headers={'X-Export-Sha256': hashlib.sha256(body).hexdigest()})


def test_browser_evidence_readback_accepts_the_version_the_writer_stamps():
    from app.services.research_exports import RESEARCH_EXPORT_SCHEMA_VERSION

    run_id = uuid4()
    body = in_memory_research_export(run_id=run_id, export_kind='raw', sessions=[], records={'events': []})
    manifest, records = _evidence_reader().archive_records(_response(body), 'raw', str(run_id), 'tenant_a')
    assert manifest['export_schema_version'] == RESEARCH_EXPORT_SCHEMA_VERSION
    assert records == {'events': []}


@pytest.mark.parametrize('schema_version', ['1.1', '1.2', '1.3', '1.4', '1.5', '1.6', '1.7', '1.8', '1.9', '1.10', '1.11'])
def test_browser_evidence_readback_accepts_supported_research_schema(schema_version):

    reader = _evidence_reader()
    run_id = uuid4()
    body = in_memory_research_export(run_id=run_id, export_kind='raw', sessions=[], records={'events': []})
    output = io.BytesIO()
    with ZipFile(io.BytesIO(body)) as original, ZipFile(output, 'w') as archive:
        for name in original.namelist():
            value = original.read(name)
            if name == 'manifest.json':
                manifest = json.loads(value)
                manifest['export_schema_version'] = schema_version
                value = json.dumps(manifest).encode()
            archive.writestr(name, value)
    response = _response(output.getvalue())
    manifest, records = reader.archive_records(response, 'raw', str(run_id), 'tenant_a')
    assert manifest['export_schema_version'] == schema_version
    assert records == {'events': []}


def test_feedback_instance_export_fixture_requires_provenance():
    import pytest
    from scripts.check_export_schema import _check_examples, _load_examples

    fixture = _load_examples()
    _check_examples(fixture)
    del fixture["research_feedback_instance"]["instance_id"]
    with pytest.raises(RuntimeError, match="instance_id"):
        _check_examples(fixture)


def test_family_version_export_fixture_requires_frozen_metadata():
    import pytest
    from scripts.check_export_schema import _check_examples, _load_examples
    fixture = _load_examples()
    _check_examples(fixture)
    for field in ("family_version", "family_activated_at"):
        value = fixture["research_session_attempt"].pop(field)
        with pytest.raises(RuntimeError, match=field):
            _check_examples(fixture)
        fixture["research_session_attempt"][field] = value


def test_research_schema_requires_the_raw_revision_format_column(monkeypatch):
    import scripts.check_export_schema as check

    original = check._schema_files

    def without_format(kind, classes):
        files = original(kind, classes)
        if kind == "raw":
            records = json.loads(files["schema/records.json"])
            del records["artifact_revisions"]["columns"]["format"]
            files["schema/records.json"] = json.dumps(records).encode()
        return files

    check._check_research_schema()
    monkeypatch.setattr(check, "_schema_files", without_format)
    with pytest.raises(RuntimeError, match="artifact_revisions missing format"):
        check._check_research_schema()


@pytest.mark.parametrize("column", ["served", "run_mode"])
def test_research_schema_requires_the_served_score_columns(monkeypatch, column):
    import scripts.check_export_schema as check

    original = check._schema_files

    def without_column(kind, classes):
        files = original(kind, classes)
        if kind == "derived":
            records = json.loads(files["schema/records.json"])
            del records["scores"]["columns"][column]
            files["schema/records.json"] = json.dumps(records).encode()
        return files

    monkeypatch.setattr(check, "_schema_files", without_column)
    with pytest.raises(RuntimeError, match="scores missing served or run_mode"):
        check._check_research_schema()


@pytest.mark.parametrize(
    ("record_class", "change", "message"),
    [
        ("scores", "drop", "score rows missing score_status"),
        ("reports", "drop", "score rows missing score_status"),
        ("scores", "dimension_evidence", "scores exposes retired scorer fields"),
    ],
)
def test_research_schema_requires_score_status_and_no_retired_score_fields(monkeypatch, record_class, change, message):
    import scripts.check_export_schema as check

    original = check._schema_files

    def changed(kind, classes):
        files = original(kind, classes)
        if kind == "derived":
            records = json.loads(files["schema/records.json"])
            columns = records[record_class]["columns"]
            if change == "drop":
                del columns["score_status"]
            else:
                columns[change] = "JSON"
            files["schema/records.json"] = json.dumps(records).encode()
        return files

    monkeypatch.setattr(check, "_schema_files", changed)
    with pytest.raises(RuntimeError, match=message):
        check._check_research_schema()


def test_empty_archive_has_schema_and_canonical_event_digest():
    from app.services import research_exports

    body = in_memory_research_export(
        run_id=uuid4(), export_kind="derived", sessions=[], records={"scores": []},
    )
    with ZipFile(io.BytesIO(body)) as archive:
        assert archive.read("README.md").decode() == EXPORT_README
        schema = json.loads(archive.read("schema/records.json"))
        assert "dimension_evidence" not in schema["scores"]["columns"]
        assert schema["scores"]["columns"]["score_status"] == "VARCHAR"
        assert schema["scores"]["join_keys"] == ["session_id", "score_run_id", "score_result_id"]
    assert research_exports._event_digest([]) == hashlib.sha256(b"").hexdigest()
    events = [
        {"stream_position": 2, "event_type": "b", "occurred_at": "2026-10-12T00:00:00+00:00", "payload": {"z": "é", "a": 1}},
        {"stream_position": 1, "event_type": "a", "occurred_at": "2026-10-12T00:00:00+00:00", "payload": {}},
    ]
    expected = b''.join(json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
                        for row in reversed(events))
    assert research_exports._event_digest(events) == hashlib.sha256(expected).hexdigest()
