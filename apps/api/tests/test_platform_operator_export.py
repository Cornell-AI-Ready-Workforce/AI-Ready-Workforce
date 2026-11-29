from __future__ import annotations

import base64
import io
import json
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.principal_context import PrincipalContext, get_current_principal
from app.db.router import TenantRoutingError
from app.db.session import SessionLocal
from app.models.entities import (
    AnalyticsAICallSummaryModel,
    AnalyticsDeliveryEventModel,
)
from app.models.assessments import (
    AssessmentParticipantModel,
)
from app.models.events import (
    AuditLogModel,
    EventLogModel,
    PlatformOperatorAuditLogModel,
)
from app.models.workspace import (
    CandidateWorkspaceMessageModel,
)
from app.models.sessions import (
    DeliverableModel,
    OralResponseModel,
    SessionModel,
    WorkspaceDictationRecordingModel,
)
from app.models.jobs import (
    JobRunModel,
)
from app.models.model_calls import (
    LLMCallRecordModel,
)
from app.models.identity import (
    MembershipModel,
    UserModel,
)
from app.models.memory import (
    MemoryEntryModel,
)
from app.schemas.identity import OrganizationRecord
from app.db.analytics_outbox import cohort_id_for
from helpers import create_frozen_session


def _organization(organization_id: str) -> OrganizationRecord:
    return OrganizationRecord(
        organization_id=organization_id,
        slug=organization_id.replace("_", "-"),
        name=organization_id.replace("_", " ").title(),
    )


def _zip(response) -> ZipFile:
    return ZipFile(io.BytesIO(response.content))


def _jsonl(archive: ZipFile, path: str) -> list[dict]:
    body = archive.read(path).decode("utf-8")
    return [json.loads(line) for line in body.splitlines() if line]


def _operator_export_audit_rows() -> list[PlatformOperatorAuditLogModel]:
    with SessionLocal() as db:
        return (
            db.execute(
                select(PlatformOperatorAuditLogModel)
                .where(
                    PlatformOperatorAuditLogModel.action
                    == "operator_candidate_data_export"
                )
                .order_by(PlatformOperatorAuditLogModel.created_at)
            )
            .scalars()
            .all()
        )


@pytest.mark.parametrize("isolation_tier", ["shared", "dedicated"])
def test_operator_export_archives_every_registered_organization_under_delegated_principals(
    client,
    operator_headers,
    monkeypatch,
    isolation_tier,
) -> None:
    from app.services import platform_operator_exports

    organizations = [_organization("tenant_a"), _organization("tenant_b")]
    monkeypatch.setattr(get_settings(), "deploy_tier", isolation_tier)
    monkeypatch.setattr(get_settings(), "dedicated_tenant_id", "tenant_a")
    monkeypatch.setattr(get_settings(), "dedicated_tenant_slug", "tenant-a")
    observed_principals: list[PrincipalContext] = []
    monkeypatch.setattr(platform_operator_exports, "list_organizations", lambda: organizations)
    monkeypatch.setattr(
        platform_operator_exports,
        "get_tenant_config",
        lambda tenant_id: SimpleNamespace(isolation_tier=isolation_tier if tenant_id == "tenant_a" else "shared"),
    )

    def read_tenant(tenant_id: str) -> dict[str, bytes]:
        principal = get_current_principal()
        assert isinstance(principal, PrincipalContext)
        assert principal.tenant_id == tenant_id
        observed_principals.append(principal)
        row = {"id": tenant_id, "candidate_id": f"candidate-{tenant_id}"}
        return {"tables/sessions.jsonl": (json.dumps(row) + "\n").encode(), "tables/score_results.jsonl": b""}

    monkeypatch.setattr(
        platform_operator_exports,
        "read_tenant_candidate_data",
        read_tenant,
    )

    response = client.get(
        "/v1/operator/candidate-data.zip",
        headers={**operator_headers, "X-Request-Id": "operator-export-1"},
    )

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/zip")
    assert response.headers["content-disposition"] == (
        'attachment; filename="aiw-candidate-data.zip"'
    )
    with _zip(response) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert [item["organization_id"] for item in manifest["organizations"]] == [
            "tenant_a",
            "tenant_b",
        ]
        assert _jsonl(archive, "organizations/0001/tables/sessions.jsonl")[0][
            "candidate_id"
        ] == "candidate-tenant_a"
        assert _jsonl(archive, "organizations/0002/tables/sessions.jsonl")[0][
            "candidate_id"
        ] == "candidate-tenant_b"
    assert {principal.user_id for principal in observed_principals} == {
        "operator@cornell.edu"
    }
    assert get_current_principal() is None
    audit_rows = _operator_export_audit_rows()
    assert [(row.actor_subject, row.outcome, row.request_id) for row in audit_rows] == [
        ("operator@cornell.edu", "success", "operator-export-1")
    ]


def test_operator_export_contains_raw_candidate_content_and_pii_but_not_credentials(
    client,
    admin_headers,
    operator_headers,
    monkeypatch,
) -> None:
    from app.services import platform_operator_exports

    seeded = create_frozen_session(
        candidate_id="candidate-raw-1",
        final_response="raw final response",
    )
    run_response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Raw candidate export run",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run_response.status_code == 201, run_response.text
    participant_response = client.post(
        f"/v1/assessment-runs/{run_response.json()['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Candidate Raw Name",
            "participant_email": "candidate.raw@example.test",
        },
    )
    assert participant_response.status_code == 201, participant_response.text

    now = datetime.now(timezone.utc)
    with SessionLocal.begin() as db:
        session = db.get(SessionModel, str(seeded.id))
        assert session is not None
        db.add(
            UserModel(
                id=session.candidate_id,
                email="candidate.identity@example.test",
                display_name="Candidate Identity Name",
                is_active=True,
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            MembershipModel(
                id="candidate-membership-1",
                user_id=session.candidate_id,
                organization_id="tenant_a",
                role="candidate",
                is_active=True,
                created_at=now,
                updated_at=now,
            )
        )
        next_position = (
            db.scalar(
                select(func.max(EventLogModel.stream_position)).where(
                    EventLogModel.tenant_id == "tenant_a",
                    EventLogModel.session_id == str(seeded.id),
                )
            )
            or 0
        ) + 1
        db.add(
            EventLogModel(
                id="raw-event-1",
                tenant_id="tenant_a",
                session_id=str(seeded.id),
                event_type="candidate_raw_event",
                payload={"prompt": "raw candidate prompt", "query": "SELECT raw_candidate"},
                created_at=now,
                stream_position=next_position,
                occurred_at=now,
                schema_version="0.3",
                actor="candidate",
                producer="candidate_api",
                trust_class="client_observed",
                producer_event_id="raw-event-producer-1",
            )
        )
        db.add(
            CandidateWorkspaceMessageModel(
                message_id="raw-message-1",
                tenant_id="tenant_a",
                session_id=str(seeded.id),
                role="user",
                body="raw candidate assistant message",
                metadata_json={"raw": True},
                seq=1,
                created_by_actor="candidate",
                created_at=now,
            )
        )
        db.add(
            DeliverableModel(
                id="raw-deliverable-1",
                tenant_id="tenant_a",
                session_id=str(seeded.id),
                part_id=None,
                deliverable_type="report",
                content_markdown="raw candidate deliverable",
                content_json={"answer": "raw candidate JSON"},
                embedded_artifacts=[],
                artifact_manifest={},
                raw_content_retained=True,
                status="submitted",
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            OralResponseModel(
                id="raw-oral-1",
                tenant_id="tenant_a",
                session_id=str(seeded.id),
                question_id="question-1",
                clip_type="oral",
                duration_ms=1000,
                mime_type="audio/webm",
                status="recorded",
                transcript_text="raw candidate transcript",
                transcription_model="test-model",
                request_id="raw-oral-request",
                audio_retained=True,
                audio_blob_b64=base64.b64encode(b"raw candidate audio").decode(),
                created_at=now,
                updated_at=now,
            )
        )
        raw_dictation_audio = b"raw composer dictation audio"
        raw_dictation_transcript = "raw composer dictation transcript"
        db.add(
            WorkspaceDictationRecordingModel(
                receipt_id="raw-dictation-1",
                tenant_id="tenant_a",
                session_id=str(seeded.id),
                status="transcribed",
                mime_type="audio/webm",
                duration_ms=1000,
                size_bytes=len(raw_dictation_audio),
                audio_sha256="a" * 64,
                transcript_text=raw_dictation_transcript,
                transcript_sha256="b" * 64,
                provider="openai",
                model="test-transcriber",
                provider_request_id="raw-dictation-request",
                error_code=None,
                audio_retained=True,
                audio_bytes=raw_dictation_audio,
                raw_content_purged_at=None,
                created_at=now,
                updated_at=now,
            )
        )
        db.add(
            LLMCallRecordModel(
                id="raw-llm-call-1",
                tenant_id="tenant_a",
                agent_type="assistant",
                provider="test",
                model_id_called="test-model",
                model_id_served="test-model",
                purpose="candidate_assistant",
                session_id=str(seeded.id),
                job_id=None,
                case_id=None,
                case_version=None,
                rubric_version=None,
                scorer_version=None,
                prompt_pack_version=None,
                request_fingerprint="f" * 64,
                request_params={"messages": ["raw model request"]},
                score_run_id=None,
                dimension=None,
                call_ordinal=None,
                raw_response_body="raw model response",
                latency_ms=10,
                prompt_tokens=1,
                completion_tokens=1,
                total_tokens=2,
                cost_usd=None,
                cost_source=None,
                priced_model_id=None,
                pricing_catalog_version=None,
                created_at=now,
                raw_body_purged_at=None,
            )
        )
        db.add(
            JobRunModel(
                id="unrelated-colliding-job",
                tenant_id="tenant_a",
                created_by="staff-user",
                job_type="generate_case",
                target_type="case",
                target_id=str(seeded.id),
                status="completed",
                request_payload={"unrelated": True},
                result_payload=None,
                error_code=None,
                error_detail=None,
                attempt_count=1,
                max_attempts=3,
                idempotency_scope=None,
                idempotency_key=None,
                created_at=now,
                updated_at=now,
                started_at=now,
                completed_at=now,
                next_attempt_at=None,
                lease_owner=None,
                lease_expires_at=None,
            )
        )
        db.add(
            AuditLogModel(
                id="unrelated-colliding-audit",
                tenant_id="tenant_a",
                actor_role="admin",
                action="update",
                resource_type="case",
                resource_id=str(seeded.id),
                metadata_json={"unrelated": True},
                prev_hash="a" * 64,
                entry_hash="b" * 64,
                created_at=now,
            )
        )
        db.add(
            MemoryEntryModel(
                id="unrelated-colliding-memory",
                tenant_id="tenant_a",
                layer="knowledge",
                source_entity_type="case_spec",
                source_entity_id=str(seeded.id),
                source_type="admin_approved",
                status="active",
                visibility_scope=["staff"],
                created_by="staff-user",
                reviewed_by="staff-user",
                policy_version=None,
                change_reason="unrelated",
                text_content="unrelated case authoring memory",
                metadata_json={"unrelated": True},
                created_at=now,
                updated_at=now,
            )
        )
        candidate_cohort_id = cohort_id_for("tenant_a", session.candidate_id)
        analytics_row = AnalyticsAICallSummaryModel(
            id="candidate-analytics-1",
            cohort_id=candidate_cohort_id,
            agent_type="assistant",
            resolved_model="test-model",
            latency_ms=10,
            recorded_at=now,
        )
        db.add(analytics_row)
        db.add(
            AnalyticsDeliveryEventModel(
                id="candidate-analytics-delivery-1",
                event_type="ai_call_summary",
                source_table=AnalyticsAICallSummaryModel.__tablename__,
                source_id=analytics_row.id,
                payload={"cohort_id": analytics_row.cohort_id},
                status="pending",
                attempts=0,
                next_attempt_at=now,
                lock_id=None,
                locked_until=None,
                last_error=None,
                delivered_at=None,
                created_at=now,
                updated_at=now,
            )
        )
        participant = db.get(
            AssessmentParticipantModel,
            participant_response.json()["id"],
        )
        assert participant is not None
        launch_token_hash = participant.launch_token_hash

    monkeypatch.setattr(
        platform_operator_exports,
        "get_tenant_config",
        lambda _tenant_id: SimpleNamespace(isolation_tier="shared"),
    )

    response = client.get("/v1/operator/candidate-data.zip", headers=operator_headers)

    assert response.status_code == 200, response.text
    with _zip(response) as archive:
        prefix = "organizations/0001"
        manifest = json.loads(archive.read(f"{prefix}/manifest.json"))
        assert manifest["session_artifact_count"] == 0
        participants = _jsonl(
            archive,
            f"{prefix}/tables/assessment_participants.jsonl",
        )
        assert participants[0]["participant_label"] == "Candidate Raw Name"
        assert participants[0]["participant_email"] == "candidate.raw@example.test"
        assert "launch_token_hash" not in participants[0]
        sessions = _jsonl(archive, f"{prefix}/tables/sessions.jsonl")
        exported_session = next(
            row for row in sessions if row["id"] == str(seeded.id)
        )
        assert exported_session["final_response"] == "raw final response"
        assert _jsonl(archive, f"{prefix}/tables/event_logs.jsonl")[-1]["payload"] == {
            "prompt": "raw candidate prompt",
            "query": "SELECT raw_candidate",
        }
        assert _jsonl(
            archive,
            f"{prefix}/tables/candidate_workspace_messages.jsonl",
        )[0]["body"] == "raw candidate assistant message"
        assert _jsonl(archive, f"{prefix}/tables/deliverables.jsonl")[0][
            "content_markdown"
        ] == "raw candidate deliverable"
        assert _jsonl(archive, f"{prefix}/tables/oral_responses.jsonl")[0][
            "transcript_text"
        ] == "raw candidate transcript"
        dictation = _jsonl(
            archive,
            f"{prefix}/tables/workspace_dictation_recordings.jsonl",
        )[0]
        assert dictation["transcript_text"] == "raw composer dictation transcript"
        assert dictation["audio_bytes"] == {
            "encoding": "base64",
            "data": base64.b64encode(b"raw composer dictation audio").decode(),
        }
        assert _jsonl(archive, f"{prefix}/tables/llm_call_records.jsonl")[0][
            "raw_response_body"
        ] == "raw model response"
        assert all(
            row["id"] != "unrelated-colliding-job"
            for row in _jsonl(archive, f"{prefix}/tables/job_runs.jsonl")
        )
        assert all(
            row["id"] != "unrelated-colliding-audit"
            for row in _jsonl(archive, f"{prefix}/tables/audit_logs.jsonl")
        )
        assert all(
            row["id"] != "unrelated-colliding-memory"
            for row in _jsonl(archive, f"{prefix}/tables/memory_entries.jsonl")
        )
        users = _jsonl(archive, "identity/users.jsonl")
        assert users == [
            {
                "created_at": now.isoformat(),
                "display_name": "Candidate Identity Name",
                "email": "candidate.identity@example.test",
                "id": "candidate-raw-1",
                "is_active": True,
                "updated_at": now.isoformat(),
            }
        ]
        assert _jsonl(archive, "identity/memberships.jsonl") == [
            {
                "created_at": now.isoformat(),
                "id": "candidate-membership-1",
                "is_active": True,
                "role": "candidate",
                "tenant_id": "tenant_a",
                "updated_at": now.isoformat(),
                "user_id": "candidate-raw-1",
            }
        ]
        assert _jsonl(archive, "analytics/analytics_ai_call_summaries.jsonl") == [
            {
                "agent_type": "assistant",
                "cohort_id": cohort_id_for("tenant_a", "candidate-raw-1"),
                "id": "candidate-analytics-1",
                "latency_ms": 10,
                "recorded_at": now.isoformat(),
                "resolved_model": "test-model",
            }
        ]
        assert _jsonl(archive, "analytics/analytics_delivery_events.jsonl")[0][
            "source_id"
        ] == "candidate-analytics-1"
        uncompressed = b"\n".join(archive.read(name) for name in archive.namelist())
        assert launch_token_hash.encode() not in uncompressed
        assert b"operator-password-test" not in uncompressed


def test_candidate_export_downloads_session_export_objects_from_s3(
    monkeypatch,
) -> None:
    from app.services import candidate_export_objects

    class FakePaginator:
        def paginate(self, **_kwargs):
            return [
                {
                    "Contents": [
                        {"Key": "tenant_a/exports/export-1/bundle.json"},
                        {"Key": "tenant_a/exports/export-1/scores.csv"},
                    ]
                }
            ]

    class FakeS3Client:
        def get_paginator(self, name):
            assert name == "list_objects_v2"
            return FakePaginator()

        def get_object(self, *, Bucket, Key):
            assert Bucket == "candidate-export-bucket"
            return {"Body": io.BytesIO(f"raw:{Key}".encode())}

    settings = get_settings()
    monkeypatch.setattr(settings, "object_storage_backend", "s3")
    monkeypatch.setattr(settings, "object_storage_bucket", "candidate-export-bucket")
    monkeypatch.setitem(
        sys.modules,
        "boto3",
        SimpleNamespace(client=lambda _service, **_kwargs: FakeS3Client()),
    )

    files = candidate_export_objects.candidate_object_storage_files(
        "tenant_a",
        {"export-1"},
    )

    assert files == {
        "object_storage/exports/export-1/bundle.json": (
            b"raw:tenant_a/exports/export-1/bundle.json"
        ),
        "object_storage/exports/export-1/scores.csv": (
            b"raw:tenant_a/exports/export-1/scores.csv"
        ),
    }


def test_operator_export_fails_in_full_when_any_tenant_is_unavailable(
    client,
    operator_headers,
    monkeypatch,
) -> None:
    from app.services import platform_operator_exports

    organizations = [_organization("tenant_a"), _organization("tenant_b")]
    monkeypatch.setattr(platform_operator_exports, "list_organizations", lambda: organizations)
    monkeypatch.setattr(
        platform_operator_exports,
        "get_tenant_config",
        lambda _tenant_id: SimpleNamespace(isolation_tier="shared"),
    )

    def read_tenant(tenant_id: str) -> dict[str, bytes]:
        if tenant_id == "tenant_b":
            raise TenantRoutingError("secret tenant connection detail")
        return {"tables/sessions.jsonl": b'{"final_response":"must-not-leak"}\n'}

    monkeypatch.setattr(
        platform_operator_exports,
        "read_tenant_candidate_data",
        read_tenant,
    )

    response = client.get(
        "/v1/operator/candidate-data.zip",
        headers={**operator_headers, "X-Request-Id": "operator-export-failed"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Candidate data export is temporarily unavailable. Retry the request or contact support."
    )
    assert "must-not-leak" not in response.text
    assert "secret tenant connection detail" not in response.text
    audit_rows = _operator_export_audit_rows()
    assert [(row.outcome, row.request_id) for row in audit_rows] == [
        ("error", "operator-export-failed")
    ]


@pytest.mark.parametrize(("deploy_tier", "slug", "tenant_id"), [
    ("shared", "pilot", "org_pilot"),
    ("dedicated", "other", "org_pilot"),
    ("dedicated", "pilot", "org_other"),
    ("dedicated", "pilot", None),
    ("dedicated", None, "org_pilot"),
])
def test_operator_export_rejects_nonlocal_dedicated_organization(
    client, operator_headers, monkeypatch, deploy_tier, slug, tenant_id,
):
    from app.services.org_directory import ensure_dedicated_organization

    ensure_dedicated_organization("org_pilot", slug="pilot", name="Pilot")
    monkeypatch.setattr(get_settings(), "deploy_tier", deploy_tier)
    monkeypatch.setattr(get_settings(), "dedicated_tenant_slug", slug)
    monkeypatch.setattr(get_settings(), "dedicated_tenant_id", tenant_id)
    response = client.get("/v1/operator/candidate-data.zip", headers=operator_headers)
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == (
        "Candidate data export is temporarily unavailable. Retry the request or contact support."
    )
    assert get_current_principal() is None


def test_tenant_admin_cannot_download_operator_candidate_data(
    client,
    admin_headers,
) -> None:
    response = client.get(
        "/v1/operator/candidate-data.zip",
        headers=admin_headers,
    )

    assert response.status_code == 403
