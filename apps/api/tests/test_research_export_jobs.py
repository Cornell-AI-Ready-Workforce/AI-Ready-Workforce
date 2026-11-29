from __future__ import annotations

import pytest

from app.core.config import get_settings
from test_operator_research_exports import _create_run, _tenant_headers
from research_export_helpers import research_export_storage as research_export_storage


@pytest.mark.parametrize("operator,backend", [(False, "disabled"), (False, "unknown"), (True, "disabled")])
def test_disabled_storage_refuses_research_export(client, operator_headers, monkeypatch, operator, backend):
    run = _create_run(client, tenant_id="tenant_a", title="Export job")
    monkeypatch.setattr(get_settings(), "object_storage_backend", backend)
    prefix = "/v1/operator/organizations/tenant_a" if operator else "/v1"
    response = client.post(
        f"{prefix}/assessment-runs/{run['id']}/research-export/raw",
        headers=operator_headers if operator else _tenant_headers("tenant_a"),
    )
    assert response.status_code == 503, response.text
    assert response.json()["error_code"] == "research_export_storage_unavailable"
    assert "AIW_OBJECT_STORAGE_BACKEND=s3" in response.json()["detail"]
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.jobs import JobRunModel

    with SessionLocal() as db:
        assert db.scalar(select(JobRunModel.id).where(JobRunModel.job_type == "research_export")) is None


def test_completed_export_expires_after_24_hours(client, research_export_storage):
    from datetime import datetime, timedelta, timezone

    from app.db.session import SessionLocal
    from app.models.jobs import JobRunModel
    from app.services.jobs import process_jobs_once

    run = _create_run(client, tenant_id="tenant_a", title="Expiring export")
    headers = _tenant_headers("tenant_a")
    base = f"/v1/assessment-runs/{run['id']}/research-export"
    accepted = client.post(f"{base}/raw", headers=headers).json()
    assert process_jobs_once(worker_id="research-export-expiry")
    url = f"{base}/jobs/{accepted['job_id']}/download"
    assert client.get(url, headers=headers).status_code == 200
    with SessionLocal.begin() as db:
        db.get(JobRunModel, accepted["job_id"]).completed_at = datetime.now(timezone.utc) - timedelta(hours=24, seconds=1)
    response = client.get(url, headers=headers)
    assert response.status_code == 410
    assert response.json()["error_code"] == "research_export_expired"
    assert len(research_export_storage.reads) == 1


@pytest.mark.parametrize("operator,kind", [(False, "raw"), (True, "raw"), (False, "derived")])
def test_research_export_job_lifecycle(client, operator_headers, monkeypatch, research_export_storage, operator, kind):
    from datetime import datetime, timezone
    from uuid import UUID

    from sqlalchemy import select

    from app.services import tenant_storage
    from app.db.session import SessionLocal
    from app.models.jobs import JobRunModel
    from app.services import research_exports
    from app.services.jobs import process_jobs_once

    run = _create_run(client, tenant_id="tenant_a", title="Export job")
    other_run = _create_run(client, tenant_id="tenant_a", title="Other run")
    _create_run(client, tenant_id="tenant_b", title="Other tenant")
    monkeypatch.setattr(research_exports, "_generated_at", lambda: datetime(2026, 10, 20, tzinfo=timezone.utc))
    monkeypatch.setattr(tenant_storage, "tenant_kms_key_id", lambda tenant_id: f"kms-{tenant_id}")
    if kind == "raw":
        with research_exports.build_raw_research_export(run_id=UUID(run["id"]), tenant_id="tenant_a") as archive:
            expected = archive.read()
    else:
        expected = research_exports.build_derived_research_export(run_id=UUID(run["id"]), tenant_id="tenant_a")
    built = []
    builder_name = f"build_{kind}_research_export"
    builder = getattr(research_exports, builder_name)

    def track_build(**kwargs):
        result = builder(**kwargs)
        built.append(result)
        return result

    monkeypatch.setattr(research_exports, builder_name, track_build)
    prefix = "/v1/operator/organizations/tenant_a" if operator else "/v1"
    headers = operator_headers if operator else _tenant_headers("tenant_a")
    base = f"{prefix}/assessment-runs/{run['id']}/research-export"
    accepted = client.post(f"{base}/{kind}", headers=headers)
    assert accepted.status_code == 202, accepted.text
    payload = accepted.json()
    assert payload == {"job_id": payload["job_id"], "kind": kind, "status": "pending"}
    job_url = f"{base}/jobs/{payload['job_id']}"
    with SessionLocal() as db:
        rows = db.scalars(select(JobRunModel).where(JobRunModel.job_type == "research_export")).all()
        assert len(rows) == 1
        assert rows[0].target_id == run["id"]
    assert not research_export_storage.writes
    assert not built
    assert client.get(job_url, headers=headers).json() == {
        **payload, "error_code": None, "filename": None,
    }
    early = client.get(f"{job_url}/download", headers=headers)
    assert early.status_code == 409
    assert early.json()["error_code"] == "research_export_not_ready"
    for suffix in ("", "/download"):
        assert client.get(job_url.replace(run["id"], other_run["id"]) + suffix, headers=headers).status_code == 404
        foreign_url = job_url.replace("organizations/tenant_a", "organizations/tenant_b") if operator else job_url
        foreign_headers = operator_headers if operator else _tenant_headers("tenant_b")
        assert client.get(foreign_url + suffix, headers=foreign_headers).status_code == 404
    original_put = research_export_storage.put_object

    def put_while_running(**kwargs):
        assert client.get(job_url, headers=headers).json()["status"] == "running"
        return original_put(**kwargs)

    monkeypatch.setattr(research_export_storage, "put_object", put_while_running)
    assert process_jobs_once(worker_id="research-export-test")
    assert len(built) == 1
    if kind == "raw":
        assert built[0].closed
    filename = f"assessment-run-{run['id']}-research-{kind}.zip"
    assert client.get(job_url, headers=headers).json() == {
        **payload, "status": "completed", "error_code": None, "filename": filename,
    }
    write, = research_export_storage.writes
    assert write["Key"].startswith(f"tenant_a/research-exports/{run['id']}/{payload['job_id']}/")
    assert write["SSEKMSKeyId"] == "kms-tenant_a"
    assert write["ServerSideEncryption"] == "aws:kms"
    assert write["ContentType"] == "application/zip"
    assert write["Tagging"] == "aiw-retention=research-export"
    assert write["Body"] == expected
    downloaded = client.get(f"{job_url}/download", headers=headers)
    assert downloaded.status_code == 200
    assert downloaded.content == expected
    assert downloaded.headers["content-type"] == "application/zip"
    assert downloaded.headers["content-disposition"] == f'attachment; filename="{filename}"'
    generic_result = client.get(f"/v1/jobs/{payload['job_id']}/result", headers=_tenant_headers("tenant_a"))
    assert generic_result.status_code == 200
    assert "uri" not in generic_result.json()["result"]
    assert "s3://" not in generic_result.text
    if not operator:
        from app.models.events import AuditLogModel

        assert client.get(f"{job_url}/download", headers=headers).status_code == 200
        with SessionLocal() as db:
            downloads = db.scalars(select(AuditLogModel).where(
                AuditLogModel.action == "download", AuditLogModel.resource_id == run["id"],
            )).all()
            assert len(downloads) == 2
            assert all(row.resource_type == f"assessment_run_research_{kind}" for row in downloads)
            assert all(row.metadata_json == {"job_id": payload["job_id"], "sha256": downloaded.headers["X-Export-Sha256"]}
                       for row in downloads)
    assert all(stream.closed for stream in research_export_storage.reads)
    assert client.get(f"{base}/{kind}.zip", headers=headers).status_code == 405


def test_storage_write_failure_is_retryable_and_has_no_download(client, monkeypatch, research_export_storage):
    from app.services.jobs import process_jobs_once

    run = _create_run(client, tenant_id="tenant_a", title="Export failure")
    headers = _tenant_headers("tenant_a")
    base = f"/v1/assessment-runs/{run['id']}/research-export"
    accepted = client.post(f"{base}/raw", headers=headers).json()

    def fail_write(**kwargs):
        raise OSError("private candidate text must not escape")

    monkeypatch.setattr(research_export_storage, "put_object", fail_write)
    assert process_jobs_once(worker_id="research-export-test")
    job_url = f"{base}/jobs/{accepted['job_id']}"
    response = client.get(job_url, headers=headers)
    assert response.json() == {**accepted, "status": "retrying", "filename": None,
                               "error_code": "research_export_storage_unavailable"}
    assert "private candidate" not in response.text
    assert client.get(f"{job_url}/download", headers=headers).status_code == 409


@pytest.mark.parametrize("offset, age_hours, expected_status", [(-5, 23, 200), (5, 25, 410)])
def test_export_expiry_preserves_aware_timestamp(client, monkeypatch, research_export_storage, offset, age_hours, expected_status):
    from datetime import datetime, timedelta, timezone

    from app.api import research_export_response
    from app.services.jobs import process_jobs_once

    run = _create_run(client, tenant_id="tenant_a", title="Aware expiry")
    headers = _tenant_headers("tenant_a")
    base = f"/v1/assessment-runs/{run['id']}/research-export"
    accepted = client.post(f"{base}/raw", headers=headers).json()
    assert process_jobs_once(worker_id="research-export-expiry")
    get_job = research_export_response.get_research_export_job

    def get_aware_job(**kwargs):
        job = get_job(**kwargs)
        job.completed_at = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).astimezone(
            timezone(timedelta(hours=offset)),
        )
        return job

    monkeypatch.setattr(research_export_response, "get_research_export_job", get_aware_job)
    response = client.get(f"{base}/jobs/{accepted['job_id']}/download", headers=headers)
    assert response.status_code == expected_status
    if expected_status == 410:
        assert response.json()["error_code"] == "research_export_expired"
        assert not research_export_storage.reads
    else:
        assert response.content == research_export_storage.writes[0]["Body"]


@pytest.mark.parametrize("operator,delete_fails", [(False, False), (False, True), (True, False)])
def test_completion_commit_failure_removes_export_object(client, operator_headers, monkeypatch, research_export_storage, caplog, operator, delete_fails):
    import json
    from datetime import datetime, timezone

    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from app.db.session import SessionLocal
    from app.models.events import AuditLogModel, PlatformOperatorAuditLogModel
    from app.models.jobs import JobAttemptModel, JobRunModel
    from app.services.jobs import process_jobs_once

    run = _create_run(client, tenant_id="tenant_a", title="Completion failure")
    headers = operator_headers if operator else _tenant_headers("tenant_a")
    prefix = "/v1/operator/organizations/tenant_a" if operator else "/v1"
    base = f"{prefix}/assessment-runs/{run['id']}/research-export"
    accepted = client.post(f"{base}/raw", headers=headers).json()
    commit = Session.commit

    def fail_completion(db):
        if any(isinstance(row, JobRunModel) and row.status == "completed" for row in db.dirty):
            raise RuntimeError("synthetic completion commit failure")
        return commit(db)

    def audit_rows():
        with SessionLocal() as db:
            if operator:
                return db.scalars(select(PlatformOperatorAuditLogModel).where(
                    PlatformOperatorAuditLogModel.action == "operator_assessment_run_research_raw_export",
                    PlatformOperatorAuditLogModel.outcome == "success",
                )).all()
            return db.scalars(select(AuditLogModel).where(
                AuditLogModel.action == "export", AuditLogModel.resource_id == run["id"],
            )).all()

    def fail_delete(**kwargs):
        raise OSError("PRIVATE cleanup uri or content")

    with monkeypatch.context() as patch:
        patch.setattr(Session, "commit", fail_completion)
        if delete_fails:
            patch.setattr(research_export_storage, "delete_object", fail_delete)
        assert process_jobs_once(worker_id="research-export-commit-failure")
    assert len(research_export_storage.writes) == 1
    assert len(research_export_storage.objects) == int(delete_fails)
    assert len(audit_rows()) == int(operator)
    if operator:
        assert audit_rows()[0].request_id == accepted["job_id"]
    if delete_fails:
        cleanup, = [json.loads(record.message) for record in caplog.records
                    if "research_export_cleanup_failed" in record.message]
        assert cleanup == {"event": "research_export_cleanup_failed", "job_id": accepted["job_id"], "error_class": "OSError"}
        assert "PRIVATE" not in caplog.text
    job_url = f"{base}/jobs/{accepted['job_id']}"
    assert client.get(job_url, headers=headers).json()["status"] == "retrying"
    assert client.get(f"{job_url}/download", headers=headers).status_code == 409
    with SessionLocal.begin() as db:
        attempt = db.scalar(select(JobAttemptModel).where(JobAttemptModel.job_id == accepted["job_id"]))
        assert attempt.error_code == "internal_error"
        assert attempt.completed_at is not None
        db.get(JobRunModel, accepted["job_id"]).next_attempt_at = datetime.now(timezone.utc)
    assert process_jobs_once(worker_id="research-export-commit-retry")
    assert len(research_export_storage.objects) == 1 + int(delete_fails)
    assert len(research_export_storage.writes) == 2
    success, = audit_rows()
    if operator:
        assert success.request_id == accepted["job_id"]
    downloaded = client.get(f"{job_url}/download", headers=headers)
    assert downloaded.content == research_export_storage.writes[-1]["Body"]
    if not operator:
        assert success.metadata_json["sha256"] == downloaded.headers["x-export-sha256"]


def test_completed_export_survives_lost_commit_acknowledgement(client, monkeypatch, research_export_storage, caplog):
    import json
    import logging

    from sqlalchemy.orm import Session

    from app.models.jobs import JobRunModel
    from app.services.jobs import process_jobs_once

    run = _create_run(client, tenant_id="tenant_a", title="Lost completion acknowledgement")
    headers = _tenant_headers("tenant_a")
    base = f"/v1/assessment-runs/{run['id']}/research-export"
    accepted = client.post(f"{base}/raw", headers=headers).json()
    commit = Session.commit

    def commit_then_raise(db):
        completing = any(isinstance(row, JobRunModel) and row.status == "completed" for row in db.dirty)
        commit(db)
        if completing:
            raise RuntimeError("synthetic lost commit acknowledgement")

    monkeypatch.setattr(Session, "commit", commit_then_raise)
    with caplog.at_level(logging.INFO, logger="aiw.jobs"):
        assert process_jobs_once(worker_id="research-export-lost-ack")
    event, = [json.loads(record.message) for record in caplog.records
              if "job_completion_ack_lost" in record.message]
    assert event["job_id"] == accepted["job_id"]
    assert event["status"] == "completed"
    assert event["error_code"] == "internal_error"
    assert "synthetic lost commit acknowledgement" not in caplog.text
    job_url = f"{base}/jobs/{accepted['job_id']}"
    assert client.get(job_url, headers=headers).json()["status"] == "completed"
    assert len(research_export_storage.objects) == 1
    assert client.get(f"{job_url}/download", headers=headers).content == research_export_storage.writes[0]["Body"]
    assert not process_jobs_once(worker_id="research-export-lost-ack")


def test_operator_download_closes_object_when_audit_fails(client, operator_headers, monkeypatch, research_export_storage):
    from app.services import platform_operator_research_exports
    from app.services.jobs import process_jobs_once

    run = _create_run(client, tenant_id="tenant_a", title="Download audit failure")
    base = f"/v1/operator/organizations/tenant_a/assessment-runs/{run['id']}/research-export"
    accepted = client.post(f"{base}/raw", headers=operator_headers).json()
    assert process_jobs_once(worker_id="research-export-audit-failure")
    audit = platform_operator_research_exports._audit

    def fail_download_audit(**kwargs):
        if kwargs["action"] == "operator_research_export_download" and kwargs["outcome"] == "success":
            raise RuntimeError("synthetic download audit failure")
        return audit(**kwargs)

    monkeypatch.setattr(platform_operator_research_exports, "_audit", fail_download_audit)
    with pytest.raises(RuntimeError, match="synthetic download audit failure"):
        client.get(f"{base}/jobs/{accepted['job_id']}/download", headers=operator_headers)
    stream, = research_export_storage.reads
    assert stream.closed


@pytest.mark.parametrize("status", ["pending", "running", "retrying", "completed", "failed_permanent"])
def test_submit_reuses_only_active_job(client, research_export_storage, status):
    from app.db.session import SessionLocal
    from app.models.jobs import JobRunModel

    run = _create_run(client, tenant_id="tenant_a", title="Reusable export")
    headers = _tenant_headers("tenant_a")
    base = f"/v1/assessment-runs/{run['id']}/research-export"
    first = client.post(f"{base}/raw", headers=headers).json()
    with SessionLocal.begin() as db:
        db.get(JobRunModel, first["job_id"]).status = status
    second = client.post(f"{base}/raw", headers=headers)
    assert second.status_code == 202
    if status in {"pending", "running", "retrying"}:
        assert second.json() == {**first, "status": status}
    else:
        assert second.json()["job_id"] != first["job_id"]
    different_kind = client.post(f"{base}/derived", headers=headers)
    assert different_kind.status_code == 202
    assert different_kind.json()["job_id"] != first["job_id"]


def test_sensitive_export_fails_once_with_its_code(client, monkeypatch, research_export_storage):
    from app.db.session import SessionLocal
    from app.models.jobs import JobRunModel
    from app.services import research_exports
    from app.services.jobs import process_jobs_once

    run = _create_run(client, tenant_id="tenant_a", title="Sensitive export")
    headers = _tenant_headers("tenant_a")
    base = f"/v1/assessment-runs/{run['id']}/research-export"
    accepted = client.post(f"{base}/raw", headers=headers).json()

    def sensitive(**kwargs):
        raise research_exports.ResearchExportSensitiveDataError("private candidate text")

    monkeypatch.setattr(research_exports, "build_raw_research_export", sensitive)
    assert process_jobs_once(worker_id="research-export-test")
    response = client.get(f"{base}/jobs/{accepted['job_id']}", headers=headers)
    assert response.json() == {**accepted, "status": "failed_permanent", "filename": None,
                               "error_code": "research_export_sensitive_data"}
    with SessionLocal.begin() as db:
        job = db.get(JobRunModel, accepted["job_id"])
        assert job.attempt_count == 1
        assert job.error_code == "research_export_sensitive_data"
        assert "private candidate" not in job.error_detail
        # Historical generic classifications still expose the allowlisted detail code.
        job.error_code = "internal_error"
    assert client.get(f"{base}/jobs/{accepted['job_id']}", headers=headers).json()["error_code"] == "research_export_sensitive_data"
    assert not process_jobs_once(worker_id="research-export-test")
    assert not research_export_storage.objects


def test_concurrent_submissions_enqueue_one_export(client, research_export_storage):
    from concurrent.futures import ThreadPoolExecutor
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.jobs import JobRunModel

    run = _create_run(client, tenant_id="tenant_a", title="Concurrent export")
    headers = _tenant_headers("tenant_a")
    url = f"/v1/assessment-runs/{run['id']}/research-export/raw"
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: client.post(url, headers=headers), range(2)))
    assert all(response.status_code == 202 for response in responses)
    assert len({response.json()["job_id"] for response in responses}) == 1
    with SessionLocal() as db:
        assert len(db.scalars(select(JobRunModel).where(JobRunModel.job_type == "research_export")).all()) == 1


@pytest.mark.parametrize("operator,delete_fails", [(False, False), (False, True), (True, False)])
def test_superseded_export_removes_object_without_success_audit(client, operator_headers, monkeypatch, research_export_storage, operator, delete_fails):
    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models.events import AuditLogModel, PlatformOperatorAuditLogModel
    from app.models.jobs import JobRunModel
    from app.services.jobs import process_jobs_once

    run = _create_run(client, tenant_id="tenant_a", title="Superseded export")
    prefix = "/v1/operator/organizations/tenant_a" if operator else "/v1"
    headers = operator_headers if operator else _tenant_headers("tenant_a")
    base = f"{prefix}/assessment-runs/{run['id']}/research-export"
    accepted = client.post(f"{base}/raw", headers=headers).json()
    upload = research_export_storage.upload_fileobj

    def supersede(*args, **kwargs):
        upload(*args, **kwargs)
        with SessionLocal.begin() as db:
            db.get(JobRunModel, accepted["job_id"]).attempt_count += 1

    def fail_delete(**kwargs):
        raise OSError("PRIVATE cleanup uri or content")

    if delete_fails:
        monkeypatch.setattr(research_export_storage, "delete_object", fail_delete)
    monkeypatch.setattr(research_export_storage, "upload_fileobj", supersede)
    assert process_jobs_once(worker_id="research-export-test")
    assert research_export_storage.writes
    assert len(research_export_storage.objects) == int(delete_fails)
    with SessionLocal() as db:
        assert db.get(JobRunModel, accepted["job_id"]).status == "running"
        assert db.scalar(select(AuditLogModel.id).where(AuditLogModel.action == "export")) is None
        assert db.scalar(select(PlatformOperatorAuditLogModel.id).where(
            PlatformOperatorAuditLogModel.action == "operator_assessment_run_research_raw_export",
            PlatformOperatorAuditLogModel.outcome == "success",
        )) is None


@pytest.mark.parametrize("kind", ["raw", "derived"])
def test_local_storage_supports_evidence_archive_readback(client, monkeypatch, tmp_path, kind):
    import runpy
    from pathlib import Path

    from research_export_helpers import export_job

    monkeypatch.setattr(get_settings(), "object_storage_backend", "local")
    monkeypatch.setattr(get_settings(), "object_storage_local_root", str(tmp_path))
    run = _create_run(client, tenant_id="tenant_a", title="Local export")
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/{kind}", headers=_tenant_headers("tenant_a"))
    readback = runpy.run_path(str(Path(__file__).resolve().parents[2] / "app/tests/support/evidence_readback.py"))
    manifest, _ = readback["archive_records"](response, kind, run["id"], "tenant_a")
    assert manifest["run_id"] == run["id"]
    archive, = tmp_path.rglob("*.zip")
    assert archive.read_bytes() == response.content


def test_stored_export_read_failure_is_sanitized(client, monkeypatch, research_export_storage):
    from research_export_helpers import export_job

    run = _create_run(client, tenant_id="tenant_a", title="Stored export")
    headers = _tenant_headers("tenant_a")
    base = f"/v1/assessment-runs/{run['id']}/research-export"
    response = export_job(client, f"{base}/derived", headers=headers)
    assert response.status_code == 200
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.jobs import JobRunModel

    with SessionLocal() as db:
        job_id = db.scalar(select(JobRunModel.id).where(JobRunModel.job_type == "research_export"))

    def fail_read(**kwargs):
        raise OSError("private candidate text")

    monkeypatch.setattr(research_export_storage, "get_object", fail_read)
    response = client.get(f"{base}/jobs/{job_id}/download", headers=headers)
    assert response.status_code == 503
    assert response.json()["error_code"] == "research_export_storage_unavailable"
    assert "private candidate" not in response.text
