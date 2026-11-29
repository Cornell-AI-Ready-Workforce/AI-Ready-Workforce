from __future__ import annotations

import asyncio
import base64
import gc
import hashlib
import io
import json
import logging
import os
import tracemalloc
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID, uuid4
from zipfile import ZipFile

import pytest

from research_export_helpers import export_job, research_export_storage  # noqa: F401

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.session import SessionLocal
from app.main import app
from app.models.sessions import (
    SessionModel,
    WorkspaceDictationRecordingModel,
)
from app.models.assessments import (
    AssessmentParticipantModel,
)
from app.models.workspace import (
    CandidateWorkspaceArtifactModel,
    CandidateWorkspaceArtifactRevisionModel,
    CandidateWorkspaceChangeSetModel,
    CandidateWorkspaceMessageModel,
    CandidateWorkspaceToolInvocationModel,
)
from app.models.entities import (
    EmployerSessionViewModel,
    HumanReviewModel,
    ReviewQueueModel,
)
from app.models.events import (
    EventLogModel,
)
from app.models.model_calls import (
    LLMCallRecordModel,
)
from app.repositories.runtime import session_repository
from helpers import STEPS_LEVELS, create_frozen_session, persist_scored_result, steps_score


pytestmark = pytest.mark.usefixtures("research_export_storage")


from research_export_readme import EXPORT_README


def test_empty_archive_has_schema_and_canonical_event_digest():
    from app.services import research_exports

    body = research_exports._build_research_export(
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


@pytest.mark.parametrize("occurred_at, expected_at", [
    ("2026-10-11T17:00:00-07:00", "2026-10-12T00:00:00+00:00"),
    ("2026-10-12T02:00:00+02:00", "2026-10-12T00:00:00+00:00"),
    ("2026-10-12T00:00:00Z", "2026-10-12T00:00:00+00:00"),
    ("2026-10-12T00:00:00.000000Z", "2026-10-12T00:00:00+00:00"),
    ("2026-10-11T17:00:00.1234-07:00", "2026-10-12T00:00:00.123400+00:00"),
])
def test_event_digest_normalizes_timestamp_to_utc(occurred_at, expected_at):
    from app.services.research_exports import _event_digest

    canonical = {"stream_position": 1, "event_type": "session_started",
                 "occurred_at": expected_at, "payload": {}}
    expected = hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert _event_digest([{**canonical, "occurred_at": occurred_at}]) == expected


def test_event_digest_rejects_naive_timestamp():
    from app.services.research_exports import _event_digest

    with pytest.raises(ValueError, match="event_digest occurred_at must include a time zone"):
        _event_digest([{"stream_position": 1, "event_type": "session_started",
                        "occurred_at": "2026-10-12T00:00:00", "payload": {}}])


def test_schema_13_metadata_and_event_digests(client, admin_headers, monkeypatch):
    from app.core.config import get_settings
    from app.events.registry import EVENT_DEFINITIONS, PRODUCERS, EventDefinition
    from app.events.scoring_evidence import SCORING_EVIDENCE_RULES

    run, session_ids = _seed_derived_attempt_pair(client, admin_headers)
    sources = dict(zip(session_ids, ("timebox", "participant")))
    with SessionLocal() as db:
        for session_id, source in sources.items():
            db.get(SessionModel, session_id).submit_source = source
        db.commit()
    monkeypatch.setitem(EVENT_DEFINITIONS, "new_test_event", EventDefinition(
        event_type="new_test_event", allowed_producers=frozenset({"assistant"}),
        privacy_class="metadata", scoring_eligible=True,
    ))
    digests = {}
    for kind in ("raw", "derived"):
        response = export_job(client,
            f"/v1/assessment-runs/{run['id']}/research-export/{kind}", headers=admin_headers,
        )
        assert response.status_code == 200, response.text
        with _archive(response) as archive:
            assert archive.namelist() == sorted(archive.namelist())
            assert archive.read("README.md").decode() == EXPORT_README
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["exporter"] == {
                "git_sha": get_settings().git_sha, "app_version": get_settings().api_version,
            }
            assert set(manifest["files"]) == set(archive.namelist()) - {"manifest.json"}
            for path, metadata in manifest["files"].items():
                assert metadata["sha256"] == hashlib.sha256(archive.read(path)).hexdigest()
            schema = json.loads(archive.read("schema/records.json"))
            for name in (("sessions", "submissions") if kind == "raw" else ("participant_context",)):
                assert "submit_source" in schema[name]["columns"]
                rows = _jsonl(archive, f"records/{name}.jsonl")
                assert {row["id" if name == "sessions" else "session_id"]: row["submit_source"] for row in rows} == sources
            assert set(schema) == {
                path.removeprefix("records/").removesuffix(".jsonl")
                for path in archive.namelist() if path.startswith("records/")
            }
            for name, definition in schema.items():
                assert set(definition["join_keys"]) <= set(definition["columns"])
                for row in _jsonl(archive, f"records/{name}.jsonl"):
                    assert set(row) == set(definition["columns"]), name
            events_schema = json.loads(archive.read("schema/events.json"))
            assert set(events_schema["events"]) == set(EVENT_DEFINITIONS)
            for name, definition in EVENT_DEFINITIONS.items():
                assert events_schema["events"][name] == {
                    "allowed_producers": sorted(definition.allowed_producers),
                    "privacy_class": definition.privacy_class,
                    "scoring_eligible": definition.scoring_eligible,
                    "payload_schema_version": definition.payload_schema_version,
                    "scoring_allowlisted": name in SCORING_EVIDENCE_RULES,
                }
            assert events_schema["producers"] == {
                name: {"actor": producer.actor.value, "trust_class": producer.trust_class.value}
                for name, producer in PRODUCERS.items()
            }
            if kind == "raw":
                events = _jsonl(archive, "records/events.jsonl")
                for session_id in session_ids:
                    canonical = "".join(json.dumps(
                        {**{key: event[key] for key in ("stream_position", "event_type", "payload")},
                         "occurred_at": datetime.fromisoformat(event["occurred_at"]).astimezone(timezone.utc).isoformat()},
                        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                    ) for event in sorted(events, key=lambda row: row["stream_position"])
                        if event["session_id"] == session_id)
                    digests[session_id] = hashlib.sha256(canonical.encode()).hexdigest()
                assert schema["llm_calls"]["columns"]["step_index"] == "INTEGER"
                assert "assistant_turn_id" in schema["llm_calls"]["join_keys"]
            assert {row["session_id"]: row["event_digest"] for row in manifest["sessions"]} == digests


def test_derived_export_keeps_score_history_and_calibration(client, admin_headers):
    from app.models.entities import (
        CalibrationAdjudicationModel, CalibrationCohortModel, CalibrationScoreModel,
        ScoreRunModel, SubmissionReviewModel,
    )

    run, session_ids = _seed_derived_attempt_pair(client, admin_headers)
    session_id = session_ids[0]
    historical_id, review_id, calibration_id, adjudication_id = [str(uuid4()) for _ in range(4)]
    dimensions = [{"dimension": "delegation", "score": 0.6, "confidence": 0.9}]
    with SessionLocal.begin() as db:
        db.add(ScoreRunModel(
            id=historical_id, tenant_id="tenant_a", session_id=session_id,
            scorer_version="previous", rubric_record_id=str(uuid4()), rubric_version="v1", is_current=False,
        ))
        db.add(CalibrationCohortModel(id=str(uuid4()), tenant_id="tenant_a", cohort_id="cohort-1", label="fixture"))
        db.add(SubmissionReviewModel(
            id=review_id, tenant_id="tenant_a", session_id=session_id, reviewer_id="reviewer-1",
            dimension_scores=dimensions, composite_score=0.6,
        ))
        db.flush()
        db.add(CalibrationScoreModel(
            id=calibration_id, tenant_id="tenant_a", session_id=session_id, cohort_id="cohort-1",
            review_id=review_id, reviewer_id="reviewer-1", dimension_scores=dimensions, composite_score=0.6,
        ))
        db.add(CalibrationAdjudicationModel(
            id=adjudication_id, tenant_id="tenant_a", session_id=session_id, adjudicator_id="reviewer-2",
            classification="confirmed", dimension_scores=dimensions, adjudicator_note="fixture",
            blind_review_ids=[review_id], instrument_hash="a" * 64, rubric_version="v1", model_id="test",
        ))
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/derived", headers=admin_headers)
    assert response.status_code == 200, response.text
    with _archive(response) as archive:
        runs = _jsonl(archive, "records/score_runs.jsonl")
        assert historical_id in {row["id"] for row in runs}
        assert len(runs) == 3
        for name, expected_id in (("calibration_scores", calibration_id), ("calibration_adjudications", adjudication_id)):
            rows = _jsonl(archive, f"records/{name}.jsonl")
            assert [row["id"] for row in rows] == [expected_id]
            assert rows[0]["dimension_scores"] == [{"dimension": "delegation", "score": 0.6}]
        score = next(row for row in _jsonl(archive, "records/scores.jsonl") if row["session_id"] == session_id)
        assert not {"dimension_evidence", "trigger_evidence", "llm_traces", "judgment_annotations"} & score.keys()


@pytest.mark.parametrize("kind", ["raw", "derived"])
def test_assessment_export_audit_contains_archive_checksum(client, admin_headers, kind):
    from app.models.events import AuditLogModel

    run, _ = _seed_attempt_pair(client, admin_headers)
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/{kind}", headers=admin_headers)
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        row = db.scalars(select(AuditLogModel).where(
            AuditLogModel.action == "export",
            AuditLogModel.resource_type == f"assessment_run_research_{kind}",
            AuditLogModel.resource_id == run["id"],
        )).one()
        assert row.metadata_json == {"format": "zip", "sha256": response.headers["x-export-sha256"]}


def _archive(response) -> ZipFile:
    return ZipFile(io.BytesIO(response.content))


def _jsonl(archive: ZipFile, path: str) -> list[dict]:
    return [json.loads(line) for line in archive.read(path).decode("utf-8").splitlines() if line]


def _seed_attempt_pair(client, admin_headers, *, session_count=2) -> tuple[dict, list[str]]:
    first = create_frozen_session(
        candidate_id="research-candidate-a1",
        status="scored",
        final_response="Attempt 1 final response body",
        policy={
            "role_context": {"role": "Operations analyst", "unit": "Research"},
            "administered_duration_minutes": 45,
            "feedback_condition": "self_reflection",
        },
    )
    second = first.model_copy(
        update={
            "id": uuid4(),
            "candidate_id": "research-candidate-a2",
            "final_response": "Attempt 2 final response body",
        }
    )
    session_repository.save_session(second)

    run_response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "WS19 research export pair",
            "task_family_id": str(first.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run_response.status_code == 201, run_response.text
    run = run_response.json()
    group_id = str(uuid4())
    now = datetime.now(timezone.utc)
    session_ids = [str(first.id), str(second.id)]
    for index in range(2, session_count):
        extra = first.model_copy(update={"id": uuid4(), "candidate_id": f"research-candidate-{index}"})
        session_repository.save_session(extra)
        session_ids.append(str(extra.id))

    with SessionLocal.begin() as db:
        for index, session_id in enumerate(session_ids, start=1):
            participant_id = str(uuid4())
            db.add(
                AssessmentParticipantModel(
                    id=participant_id,
                    organization_id="tenant_a",
                    run_id=run["id"],
                    task_family_id=str(first.task_family_id),
                    is_preview=False,
                    session_id=session_id,
                    participant_label=f"Research Candidate Attempt {index}",
                    participant_email="consented.research@example.test",
                    launch_token_hash=hashlib.sha256(f"fixture-launch-secret-{index}".encode()).hexdigest(),
                    launch_metadata={
                        "external_ref": {
                            "participant_id": "connect-participant-1",
                            "assignment_id": "connect-assignment-1",
                            "project_id": "connect-project-1",
                        },
                        **(
                            {
                                "candidate_id": "research-candidate-a1",
                                "next_attempt_participant_id": "research-participant-attempt-2",
                                "next_attempt_start_url": (
                                    "https://app.example/assessment/start?"
                                    "token=aiw_lt_abc123def456"
                                ),
                            }
                            if index == 1
                            else {}
                        ),
                    },
                    attempt_group_id=group_id if index <= 2 else str(uuid4()),
                    attempt_index=index if index <= 2 else 1,
                    attempt_role=("final_memo" if index == 2 else "baseline_evidence"),
                    source_session_id=(session_ids[0] if index == 2 else None),
                    source_pack_variant=("tessellate" if index == 2 else "swiftseal"),
                    launched_at=now,
                    submitted_at=now,
                    scored_at=now,
                    created_at=now,
                    updated_at=now,
                )
            )
            db.add(
                EventLogModel(
                    id=str(uuid4()),
                    tenant_id="tenant_a",
                    session_id=session_id,
                    event_type="workspace_message_appended",
                    payload={"message_id": f"message-{index}", "instruction_length": 31},
                    created_at=now,
                    stream_position=2,
                    occurred_at=now,
                    schema_version="0.3",
                    actor="candidate",
                    producer="candidate_workspace",
                    trust_class="client_observed",
                    producer_event_id=f"research-event-message-{index}",
                )
            )
            db.add(
                EventLogModel(
                    id=str(uuid4()),
                    tenant_id="tenant_a",
                    session_id=session_id,
                    event_type="workspace_artifact_opened",
                    payload={"artifact_id": f"artifact-{index}"},
                    created_at=now,
                    stream_position=1,
                    occurred_at=now,
                    schema_version="0.3",
                    actor="candidate",
                    producer="candidate_workspace",
                    trust_class="client_observed",
                    producer_event_id=f"research-event-file-{index}",
                )
            )
            db.add(
                CandidateWorkspaceArtifactModel(
                    artifact_id=f"artifact-{index}",
                    tenant_id="tenant_a",
                    session_id=session_id,
                    artifact_type="text",
                    title=f"Attempt {index} memo",
                    status="active",
                    latest_revision_id=f"revision-{index}",
                    created_by_actor="candidate",
                    created_at=now,
                    updated_at=now,
                )
            )
            db.flush()
            db.add(
                CandidateWorkspaceArtifactRevisionModel(
                    revision_id=f"revision-{index}",
                    tenant_id="tenant_a",
                    session_id=session_id,
                    artifact_id=f"artifact-{index}",
                    parent_revision_id=None,
                    revision_number=1,
                    content=f"Attempt {index} revision body",
                    content_hash=hashlib.sha256(f"Attempt {index} revision body".encode()).hexdigest(),
                    metadata_json={},
                    created_by_actor="candidate",
                    created_by_subject="research-candidate",
                    creation_reason="candidate_save",
                    created_from_changeset_id=None,
                    client_save_id=str(uuid4()),
                    content_purged_at=None,
                    created_at=now,
                )
            )
            db.add(
                CandidateWorkspaceMessageModel(
                    message_id=f"message-{index}",
                    tenant_id="tenant_a",
                    session_id=session_id,
                    role="user" if index == 1 else "assistant",
                    body=f"Full workspace message body {index}",
                    metadata_json={"attempt": index},
                    seq=1,
                    created_by_actor="candidate" if index == 1 else "assistant",
                    created_at=now,
                )
            )
            dictation_audio = f"dictation-audio-{index}".encode()
            dictation_transcript = f"Exact dictation transcript {index}"
            db.add(
                WorkspaceDictationRecordingModel(
                    receipt_id=str(uuid4()),
                    tenant_id="tenant_a",
                    session_id=session_id,
                    status="transcribed",
                    mime_type="audio/webm",
                    duration_ms=1000 + index,
                    size_bytes=len(dictation_audio),
                    audio_sha256=hashlib.sha256(dictation_audio).hexdigest(),
                    transcript_text=dictation_transcript,
                    transcript_sha256=hashlib.sha256(
                        dictation_transcript.encode()
                    ).hexdigest(),
                    provider="openai",
                    model="test-transcriber",
                    provider_request_id=f"dictation-provider-request-{index}",
                    error_code=None,
                    audio_retained=True,
                    audio_bytes=dictation_audio,
                    raw_content_purged_at=None,
                    created_at=now,
                    updated_at=now,
                )
            )
            db.add(
                CandidateWorkspaceToolInvocationModel(
                    invocation_id=str(uuid4()),
                    tenant_id="tenant_a",
                    session_id=session_id,
                    assistant_turn_id=str(uuid4()),
                    request_message_id=f"message-{index}",
                    step_index=0,
                    provider_tool_call_id=f"tool-call-{index}",
                    tool_name="prepare_changeset",
                    arguments={
                        "instruction": f"Candidate changeset instruction {index}",
                        "files": [{"path": "memo.md", "operation": "replace"}],
                    },
                    status="requested",
                    result=None,
                    result_sha256=None,
                    error_code=None,
                    created_at=now,
                    updated_at=now,
                    completed_at=None,
                )
            )
            db.add(
                CandidateWorkspaceChangeSetModel(
                    changeset_id=str(uuid4()),
                    tenant_id="tenant_a",
                    session_id=session_id,
                    status="pending",
                    summary=f"Full changeset summary {index}",
                    rationale=f"Full changeset rationale {index}",
                    operations=[
                        {
                            "operation_type": "update_artifact",
                            "target_artifact_id": f"artifact-{index}",
                            "instruction": f"Operation detail {index}",
                        }
                    ],
                    created_by_actor="assistant",
                    supersedes_changeset_id=None,
                    apply_error_code=None,
                    created_at=now,
                    decided_at=None,
                    applied_at=None,
                )
            )
            db.add(
                LLMCallRecordModel(
                    id=str(uuid4()),
                    tenant_id="tenant_a",
                    agent_type="assistant",
                    provider="test",
                    model_id_called="test-model-alias",
                    model_id_served="test-model-served",
                    purpose="candidate_assistant",
                    session_id=session_id,
                    job_id=None,
                    case_id=None,
                    case_version="v1",
                    rubric_version=None,
                    scorer_version=None,
                    prompt_pack_version="prompt-pack-v7",
                    request_fingerprint="f" * 64,
                    request_params={"prompt_messages": [{"role": "user", "content": f"Full model prompt {index}"}]},
                    score_run_id=None,
                    dimension=None,
                    call_ordinal=None,
                    raw_response_body=f"Full model response {index}",
                    latency_ms=120 + index,
                    prompt_tokens=10,
                    completion_tokens=20,
                    total_tokens=30,
                    cost_usd=None,
                    cost_source=None,
                    priced_model_id=None,
                    pricing_catalog_version=None,
                    created_at=now,
                    raw_body_purged_at=None,
                )
            )

    return run, session_ids


def _seed_derived_attempt_pair(client, admin_headers) -> tuple[dict, list[str]]:
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    for index, session_id in enumerate(session_ids, start=1):
        score = steps_score(session_id, levels={**STEPS_LEVELS, "delegation": 2 + index})
        persist_scored_result(session_id, score.model_copy(update={"objective_metrics": {
            "verified_source_count": index,
            "candidate_explicit_verification_count": 3,
            "post_ai_validation_count": 2,
            "verification_steps": 3,
        }}))

    now = datetime.now(timezone.utc)
    with SessionLocal.begin() as db:
        for index, session_id in enumerate(session_ids, start=1):
            db.add(
                EventLogModel(
                    id=str(uuid4()),
                    tenant_id="tenant_a",
                    session_id=session_id,
                    event_type="feedback_reaction_submitted",
                    payload={
                        "useful": "yes" if index == 1 else "not_really",
                        "comment": f"Reaction answer {index}",
                    },
                    created_at=now,
                    stream_position=3,
                    occurred_at=now,
                    schema_version="0.3",
                    actor="candidate",
                    producer="session_ingest",
                    trust_class="server_asserted",
                    producer_event_id=f"research-reaction-{index}",
                )
            )
            if index == 1:
                db.add(
                    EventLogModel(
                        id=str(uuid4()),
                        tenant_id="tenant_a",
                        session_id=session_id,
                        event_type="self_reflection_submitted",
                        payload={
                            "attempt_index": 1,
                            "entries": [
                                {
                                    "dimension_key": key,
                                    "did_well": (
                                        f"Did well on {key}. I described the specific "
                                        "evidence and decisions that supported this "
                                        "reflection in enough detail for review."
                                    ),
                                    "improve_next": (
                                        f"Improve {key} next. I identified the next "
                                        "concrete check I will perform and explained why "
                                        "it should improve the next task."
                                    ),
                                }
                                for key in (
                                    "delegation",
                                    "description",
                                    "discernment",
                                    "diligence",
                                )
                            ],
                        },
                        created_at=now,
                        stream_position=4,
                        occurred_at=now,
                        schema_version="0.3",
                        actor="candidate",
                        producer="session_ingest",
                        trust_class="server_asserted",
                        producer_event_id="research-self-reflection-1",
                    )
                )
            db.add(
                EmployerSessionViewModel(
                    session_id=session_id,
                    tenant_id="tenant_a",
                    payload={
                        "analysis_label": f"Employer analysis attempt {index}",
                        "evaluator_confidence": 0.99,
                        "nested": {"modelConfidence": 0.98},
                    },
                    projection_version="employer-projection-v2",
                    stream_position=3,
                    created_at=now,
                    updated_at=now,
                )
            )
            db.add(
                HumanReviewModel(
                    session_id=session_id,
                    tenant_id="tenant_a",
                    notes_markdown=f"Review note {index}",
                    review_status="completed",
                    tags=["pilot"],
                    override_overall_score=None,
                    dimension_overrides={},
                    reviewer_id="research-reviewer",
                    tool_version_at_decision="review-tool-v1",
                    notice_delivered_at=now,
                    created_at=now,
                    updated_at=now,
                )
            )
            db.add(
                ReviewQueueModel(
                    session_id=session_id,
                    tenant_id="tenant_a",
                    status="resolved",
                    reason="pilot_quality_review",
                    created_by="research-reviewer",
                    reviewer_note=f"Queue note {index}",
                    resolution="confirmed",
                    created_at=now,
                    updated_at=now,
                )
            )
    return run, session_ids


def _assert_no_confidence_keys(value) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            assert "confidence" not in key.replace("_", "").lower()
            _assert_no_confidence_keys(item)
    elif isinstance(value, list):
        for item in value:
            _assert_no_confidence_keys(item)


def test_research_export_openapi_describes_zip_body_and_checksum_header() -> None:
    schema = app.openapi()
    for prefix in ("/v1", "/v1/operator/organizations/{organization_id}"):
        response = schema["paths"][f"{prefix}/assessment-runs/{{run_id}}/research-export/jobs/{{job_id}}/download"]["get"][
            "responses"
        ]["200"]
        assert response["content"]["application/zip"]["schema"] == {
            "format": "binary",
            "type": "string",
        }
        assert response["headers"]["X-Export-Sha256"]["schema"] == {
            "pattern": "^[a-f0-9]{64}$",
            "type": "string",
        }


def test_telemetry_raw_events_and_derived_session_totals(client, admin_headers):
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    start = datetime(2026, 9, 7, tzinfo=timezone.utc)
    signals = [
        ("candidate_paste", {"target": "composer", "chars": 30, "lines": 2, "at_ms_from_start": 500}),
        ("candidate_paste", {"target": "editor", "chars": 100, "lines": 1, "at_ms_from_start": 800}),
        ("tab_visibility_changed", {"state": "hidden", "at_ms_from_start": 1000}),
        ("tab_visibility_changed", {"state": "hidden", "at_ms_from_start": 1100}),
        ("tab_visibility_changed", {"state": "visible", "at_ms_from_start": 3500}),
        ("tab_visibility_changed", {"state": "hidden", "at_ms_from_start": 5000}),
        ("window_focus_changed", {"state": "blurred", "at_ms_from_start": 1000}),
        ("window_focus_changed", {"state": "blurred", "at_ms_from_start": 1100}),
        ("window_focus_changed", {"state": "focused", "at_ms_from_start": 3500}),
    ]
    session_repository.append_events(UUID(session_ids[0]), [
        {"event_type": "session_started", "payload": {"source": "preflight_accepted"}, "occurred_at": start},
        {"event_type": "session_submitted", "payload": {}, "occurred_at": start + timedelta(seconds=10)},
    ], producer="session_lifecycle")
    session_repository.append_events(UUID(session_ids[0]), [
        {"event_type": kind, "payload": payload} for kind, payload in signals
    ], producer="session_ingest")
    raw = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/raw", headers=admin_headers)
    assert raw.status_code == 200
    with _archive(raw) as archive:
        exported = [row for row in _jsonl(archive, "records/events.jsonl") if row["event_type"] in {kind for kind, _ in signals}]
        assert [(row["event_type"], row["payload"]) for row in exported] == signals
    derived = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/derived", headers=admin_headers)
    assert derived.status_code == 200
    with _archive(derived) as archive:
        rows = {row["session_id"]: row for row in _jsonl(archive, "records/participant_context.jsonl")}
        expected = {"paste_count": 2, "paste_chars_max": 100, "paste_chars_total": 130,
                    "hidden_count": 2, "hidden_seconds_total": 7.5, "blurred_count": 1}
        assert {key: rows[session_ids[0]][key] for key in expected} == expected
        assert {key: rows[session_ids[1]][key] for key in expected} == dict.fromkeys(expected, 0)


def test_raw_research_export_contains_full_ordered_attempt_pair_and_checksums(
    client,
    admin_headers,
) -> None:
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    view_payload = {"artifact_id": "artifact-1", "revision_id": "revision-1", "view_mode": "preview"}
    session_repository.append_events(UUID(session_ids[0]), [
        {"event_type": "workspace_artifact_viewed", "payload": view_payload},
    ], producer="candidate_workspace")

    first_response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/raw", headers=admin_headers)
    second_response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/raw", headers=admin_headers)

    assert first_response.status_code == 200, first_response.text
    assert first_response.headers["content-type"].startswith("application/zip")
    assert first_response.headers["x-export-sha256"] == hashlib.sha256(first_response.content).hexdigest()
    with _archive(first_response) as first_archive, _archive(second_response) as second_archive:
        manifest = json.loads(first_archive.read("manifest.json"))
        assert manifest["export_schema_version"] == "1.11"
        assert manifest["export_kind"] == "raw"
        assert manifest["run_id"] == run["id"]
        assert manifest["layout"] == "per_run_record_class_jsonl"
        assert [item["session_id"] for item in manifest["sessions"]] == sorted(session_ids)
        assert manifest["checksums_scope"] == "all archive members except manifest.json"
        for path, metadata in manifest["files"].items():
            body = first_archive.read(path)
            assert metadata["sha256"] == hashlib.sha256(body).hexdigest()
            if path.startswith("records/"):
                assert metadata["row_count"] == len(_jsonl(first_archive, path))

        messages = _jsonl(first_archive, "records/workspace_messages.jsonl")
        assert {row["body"] for row in messages} == {
            "Full workspace message body 1",
            "Full workspace message body 2",
        }
        tool_invocations = _jsonl(
            first_archive,
            "records/workspace_tool_invocations.jsonl",
        )
        assert {row["arguments"]["instruction"] for row in tool_invocations} == {
            "Candidate changeset instruction 1",
            "Candidate changeset instruction 2",
        }
        changesets = _jsonl(first_archive, "records/changesets.jsonl")
        second_changeset = next(row for row in changesets if row["summary"] == "Full changeset summary 2")
        assert second_changeset["operations"][0]["instruction"] == "Operation detail 2"
        events = _jsonl(first_archive, "records/events.jsonl")
        assert [row["stream_position"] for row in events if row["session_id"] == session_ids[0]] == [1, 2, 3]
        file_accesses = _jsonl(first_archive, "records/file_accesses.jsonl")
        assert {row["event_type"] for row in file_accesses} == {"workspace_artifact_opened", "workspace_artifact_viewed"}
        view = next(row for row in file_accesses if row["event_type"] == "workspace_artifact_viewed")
        assert view["session_id"] == session_ids[0]
        assert view["payload"] == view_payload
        llm_calls = _jsonl(first_archive, "records/llm_calls.jsonl")
        first_llm_call = next(row for row in llm_calls if row["raw_response_body"] == "Full model response 1")
        assert first_llm_call["prompt_messages"][0]["content"] == "Full model prompt 1"
        assert first_llm_call["prompt_body_available"] is True
        assert "prompt_messages" not in first_llm_call["request_params"]
        assert "llm_calls" in manifest["record_class_notes"]
        assert "workspace_deliverable_selection_changed" in manifest["record_class_notes"]["deliverables"]
        assert first_llm_call["latency_ms"] == 121
        assert first_llm_call["created_at"]
        assert events[0]["occurred_at"]
        assert "latency_ms" not in events[0]
        dictation_recordings = _jsonl(
            first_archive,
            "records/workspace_dictation_recordings.jsonl",
        )
        assert {row["transcript_text"] for row in dictation_recordings} == {
            "Exact dictation transcript 1",
            "Exact dictation transcript 2",
        }
        first_dictation = next(
            row
            for row in dictation_recordings
            if row["transcript_text"] == "Exact dictation transcript 1"
        )
        assert first_dictation["audio_bytes"] == {
            "encoding": "base64",
            "data": base64.b64encode(b"dictation-audio-1").decode("ascii"),
        }
        assert first_dictation["audio_retained"] is True
        assert "workspace_dictation_recordings" in manifest["record_class_notes"]
        sessions = _jsonl(first_archive, "records/sessions.jsonl")
        assert {row["final_response"] for row in sessions} == {
            "Attempt 1 final response body",
            "Attempt 2 final response body",
        }
        participants = _jsonl(first_archive, "records/participants.jsonl")
        assert participants[0]["participant_email"] == "consented.research@example.test"
        assert "launch_token_hash" not in participants[0]
        attempt_one_metadata = next(
            row["launch_metadata"]
            for row in participants
            if row["launch_metadata"].get("candidate_id") == "research-candidate-a1"
        )
        assert attempt_one_metadata == {
            "candidate_id": "research-candidate-a1",
            "external_ref": {
                "assignment_id": "connect-assignment-1",
                "participant_id": "connect-participant-1",
                "project_id": "connect-project-1",
            },
            "next_attempt_participant_id": "research-participant-attempt-2",
        }

        assert first_archive.namelist() == second_archive.namelist()
        for path in first_archive.namelist():
            if path != "manifest.json":
                assert first_archive.read(path) == second_archive.read(path)
        second_manifest = json.loads(second_archive.read("manifest.json"))
        first_generated_at = manifest.pop("generated_at")
        second_generated_at = second_manifest.pop("generated_at")
        assert first_generated_at
        assert second_generated_at
        assert manifest == second_manifest


def test_derived_research_export_contains_scores_linkage_reactions_and_reviews_without_confidence(
    client,
    admin_headers,
) -> None:
    run, session_ids = _seed_derived_attempt_pair(client, admin_headers)

    first_response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/derived", headers=admin_headers)
    second_response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/derived", headers=admin_headers)

    assert first_response.status_code == 200, first_response.text
    assert first_response.headers["x-export-sha256"] == hashlib.sha256(first_response.content).hexdigest()
    with _archive(first_response) as first_archive, _archive(second_response) as second_archive:
        manifest = json.loads(first_archive.read("manifest.json"))
        assert manifest["export_schema_version"] == "1.11"
        assert manifest["export_kind"] == "derived"
        assert "records/workspace_dictation_recordings.jsonl" not in first_archive.namelist()
        assert [item["session_id"] for item in manifest["sessions"]] == sorted(session_ids)
        for path, metadata in manifest["files"].items():
            body = first_archive.read(path)
            assert metadata["sha256"] == hashlib.sha256(body).hexdigest()
            if path.startswith("records/"):
                assert metadata["row_count"] == len(_jsonl(first_archive, path))

        scores = _jsonl(first_archive, "records/scores.jsonl")
        first_score = next(row for row in scores if row["session_id"] == session_ids[0])
        assert first_score["scored_primary_dimensions"] == "delegation|description|discernment|diligence"
        assert first_score["overall_score"] == {
            "display_whole_number_out_of_5": 3,
            "raw_0_1": 0.65,
        }
        assert first_score["objective_metrics"] == {
            "verified_source_count": 1,
            "candidate_explicit_verification_count": 3,
            "post_ai_validation_count": 2,
            "verification_steps": 3,
        }
        assert first_score["dimension_scores"]["delegation"] == {
            "display_whole_number_out_of_5": 3,
            "raw_0_1": 0.6,
        }
        assert first_score["needs_human_review"] is False
        assert first_score["trigger_codes"] == []
        assert first_score["score_status"] is None
        assert first_score["scorer_version"] == "3e601a4d0"
        assert first_score["rubric_version"] == "recovery_day_v1"
        links = _jsonl(first_archive, "records/cross_attempt_links.jsonl")
        assert {row["attempt_index"] for row in links} == {1, 2}
        assert {row["attempt_key"] for row in links} == {"swiftseal", "tessellate"}
        second_link = next(row for row in links if row["attempt_index"] == 2)
        assert second_link["source_session_id"] == session_ids[0]
        reactions = _jsonl(first_archive, "records/reaction_responses.jsonl")
        assert {row["payload"]["comment"] for row in reactions} == {
            "Reaction answer 1",
            "Reaction answer 2",
        }
        participant_context = _jsonl(
            first_archive, "records/participant_context.jsonl"
        )
        assert {row["feedback_condition"] for row in participant_context} == {
            "self_reflection"
        }
        reflections = _jsonl(
            first_archive, "records/self_reflection_responses.jsonl"
        )
        assert len(reflections) == 1
        assert [
            entry["dimension_key"] for entry in reflections[0]["payload"]["entries"]
        ] == ["delegation", "description", "discernment", "diligence"]
        assert _jsonl(first_archive, "records/debrief_answers.jsonl") == []
        employer_analysis = _jsonl(
            first_archive,
            "records/employer_analysis.jsonl",
        )
        assert {row["payload"]["analysis_label"] for row in employer_analysis} == {
            "Employer analysis attempt 1",
            "Employer analysis attempt 2",
        }
        reviews = _jsonl(first_archive, "records/human_reviews.jsonl")
        assert {row["notes_markdown"] for row in reviews} == {
            "Review note 1",
            "Review note 2",
        }

        for path in first_archive.namelist():
            if path.endswith(".jsonl"):
                _assert_no_confidence_keys(_jsonl(first_archive, path))
                assert first_archive.read(path) == second_archive.read(path)


def test_derived_research_export_keeps_legacy_feedback_condition_null(
    client,
    admin_headers,
) -> None:
    run, session_ids = _seed_derived_attempt_pair(client, admin_headers)
    legacy = session_repository.get_session(session_ids[0])
    assert legacy is not None
    session_repository.save_session(
        legacy.model_copy(
            update={
                "policy": {
                    key: value
                    for key, value in legacy.policy.items()
                    if key != "feedback_condition"
                }
            }
        )
    )

    response = export_job(client,
        f"/v1/assessment-runs/{run['id']}/research-export/derived",
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    with _archive(response) as archive:
        context_by_session = {
            row["session_id"]: row
            for row in _jsonl(
                archive,
                "records/participant_context.jsonl",
            )
        }
    assert context_by_session[session_ids[0]]["feedback_condition"] is None
    assert (
        context_by_session[session_ids[1]]["feedback_condition"]
        == "self_reflection"
    )


def test_raw_research_export_refuses_token_bearing_nested_event_payload(
    client,
    admin_headers,
    raw_export_files,
) -> None:
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    now = datetime.now(timezone.utc)
    with SessionLocal.begin() as db:
        db.add(
            EventLogModel(
                id=str(uuid4()),
                tenant_id="tenant_a",
                session_id=session_ids[0],
                event_type="candidate_raw_event",
                payload={"nested": {"magicLinkToken": "seeded-token-bearing-event-value"}},
                created_at=now,
                stream_position=3,
                occurred_at=now,
                schema_version="0.3",
                actor="candidate",
                producer="candidate_api",
                trust_class="client_observed",
                producer_event_id="research-token-bearing-event",
            )
        )

    response = export_job(client,
        f"/v1/assessment-runs/{run['id']}/research-export/raw",
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "failed_permanent"
    assert response.json()["error_code"] == "research_export_sensitive_data"
    assert "seeded-token-bearing-event-value" not in response.text
    assert raw_export_files
    assert all(file.closed for file in raw_export_files)
    assert not Path(raw_export_files[0].name).exists()


def test_research_export_fails_whole_archive_when_one_record_class_fetch_breaks(
    client,
    admin_headers,
    monkeypatch,
    raw_export_files,
) -> None:
    from app.services import research_exports

    run, _session_ids = _seed_attempt_pair(client, admin_headers)
    real_get_session = research_exports.get_session_for_tenant

    @contextmanager
    def broken_record_store(tenant_id: str):
        with real_get_session(tenant_id) as db:
            real_execute = db.execute

            def execute(statement, *args, **kwargs):
                descriptions = getattr(statement, "column_descriptions", [])
                entity = descriptions[0].get("entity") if descriptions else None
                if entity is CandidateWorkspaceMessageModel:
                    raise OSError("seeded workspace-message store failure")
                return real_execute(statement, *args, **kwargs)

            monkeypatch.setattr(db, "execute", execute)
            yield db

    monkeypatch.setattr(
        research_exports,
        "get_session_for_tenant",
        broken_record_store,
    )
    failure_client = TestClient(app, raise_server_exceptions=False)

    response = export_job(failure_client,
        f"/v1/assessment-runs/{run['id']}/research-export/raw",
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "retrying"
    assert response.json()["error_code"] == "internal_error"
    assert response.headers["content-type"].startswith("application/json")
    assert raw_export_files
    assert all(file.closed for file in raw_export_files)
    assert not Path(raw_export_files[0].name).exists()


def test_raw_research_export_warns_and_fails_closed_when_tmp_is_unwritable(
    monkeypatch, caplog,
) -> None:
    from app.services import research_exports

    private_detail = "private candidate content must not reach logs"

    def fail_temporary_file(*args, **kwargs):
        raise OSError(private_detail)

    monkeypatch.setattr(research_exports, "NamedTemporaryFile", fail_temporary_file)
    monkeypatch.setattr(research_exports.logger, "disabled", False)
    with caplog.at_level(logging.WARNING, logger=research_exports.logger.name):
        with pytest.raises(research_exports.ResearchExportUnavailableError) as exc_info:
            research_exports.build_raw_research_export(run_id=uuid4(), tenant_id="tenant_a")

    assert exc_info.value.record_class == "archive"
    assert isinstance(exc_info.value.__cause__, OSError)
    warnings = [record for record in caplog.records if record.name == research_exports.logger.name]
    assert len(warnings) == 1
    assert warnings[0].levelno == logging.WARNING
    assert "record_class=archive error_type=OSError" in warnings[0].getMessage()
    assert warnings[0].exc_info is None
    assert private_detail not in caplog.text


def test_empty_run_returns_valid_raw_and_derived_archives(client, admin_headers) -> None:
    seeded = create_frozen_session()
    run_response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Empty research export run",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run_response.status_code == 201, run_response.text
    run_id = run_response.json()["id"]

    for export_kind in ("raw", "derived"):
        response = export_job(client,
            f"/v1/assessment-runs/{run_id}/research-export/{export_kind}",
            headers=admin_headers,
        )

        assert response.status_code == 200, response.text
        with _archive(response) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["sessions"] == []
            assert manifest["files"]
            record_files = {path: metadata for path, metadata in manifest["files"].items() if path.startswith("records/")}
            assert all(metadata["row_count"] == 0 for metadata in record_files.values())
            assert all(_jsonl(archive, path) == [] for path in record_files)


def test_raw_export_three_sessions_matches_archive_contract(client, admin_headers, monkeypatch, tmp_path):
    from app.services import research_exports

    run, _ = _seed_attempt_pair(client, admin_headers, session_count=3)
    run_id = UUID(run["id"])
    monkeypatch.setattr(research_exports, "_generated_at", lambda: datetime(2026, 9, 6, tzinfo=timezone.utc))
    with research_exports.get_session_for_tenant("tenant_a") as db:
        _, participants, session_rows, sessions = research_exports._run_scope(db, run_id=run_id, tenant_id="tenant_a")
        records = research_exports._raw_records(
            db, tenant_id="tenant_a", session_ids=[str(row.id) for row in session_rows]
        )
        records.update(research_exports._raw_scope_records(participants=participants, sessions=session_rows, provenance=db.info['scenario_provenance']))
    # Use the pre-existing in-memory archive contract as the independent writer.
    expected = research_exports._build_research_export(
        run_id=run_id,
        export_kind="raw",
        sessions=sessions,
        records=records,
        record_class_notes=research_exports._RAW_RECORD_CLASS_NOTES,
    )
    response = export_job(client, f"/v1/assessment-runs/{run_id}/research-export/raw", headers=admin_headers)
    assert response.status_code == 200, response.text
    with ZipFile(io.BytesIO(expected)) as old, _archive(response) as actual:
        assert old.namelist() == actual.namelist()
        for name in old.namelist():
            assert actual.read(name) == old.read(name)
        assert response.content == expected
    from app.services.pilot_reconstruction import reconstruct_pilot

    raw_path, derived_path = tmp_path / "raw.zip", tmp_path / "derived.zip"
    raw_path.write_bytes(response.content)
    derived = export_job(client, f"/v1/assessment-runs/{run_id}/research-export/derived", headers=admin_headers)
    assert derived.status_code == 200, derived.text
    derived_path.write_bytes(derived.content)
    _, summary = reconstruct_pilot(raw_path, derived_path)
    assert summary["archive_verification"]["raw"]["verified"] is True


def test_raw_export_memory_is_bounded_by_one_session(client, admin_headers, monkeypatch, tmp_path):
    from app.core.config import get_settings
    from app.services.export_serialization import records_jsonl, serialized_row
    from app.services.jobs import process_jobs_once

    run, session_ids = _seed_attempt_pair(client, admin_headers, session_count=40)
    now = datetime.now(timezone.utc)
    # Incompressible payloads keep archive buffering visible to the memory bound.
    with SessionLocal.begin() as db:
        for session_id in session_ids:
            for index in range(20):
                db.add(
                    EventLogModel(
                        id=str(uuid4()),
                        tenant_id="tenant_a",
                        session_id=session_id,
                        event_type="candidate_raw_event",
                        payload={"message": base64.b64encode(os.urandom(37_500)).decode()},
                        stream_position=index + 10,
                        occurred_at=now,
                        created_at=now,
                        schema_version="0.3",
                        actor="candidate",
                        producer="candidate_api",
                        trust_class="client_observed",
                        producer_event_id=str(uuid4()),
                    )
                )
    with SessionLocal() as db:
        sizes = [
            len(
                records_jsonl(
                    [
                        serialized_row(row)
                        for row in db.scalars(select(EventLogModel).where(EventLogModel.session_id == session_id))
                    ]
                )
            )
            for session_id in session_ids
        ]
    largest_session_size = max(sizes)
    monkeypatch.setattr(get_settings(), "object_storage_backend", "local")
    monkeypatch.setattr(get_settings(), "object_storage_local_root", str(tmp_path))
    accepted = client.post(f"/v1/assessment-runs/{run['id']}/research-export/raw", headers=admin_headers)
    assert accepted.status_code == 202
    gc.collect()
    tracemalloc.start()
    try:
        assert process_jobs_once(worker_id="research-export-memory")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    status = client.get(f"/v1/assessment-runs/{run['id']}/research-export/jobs/{accepted.json()['job_id']}", headers=admin_headers)
    assert status.json()["status"] == "completed"
    archive, = tmp_path.rglob("*.zip")
    assert archive.stat().st_size > 10 * largest_session_size
    # Claim and completion bookkeeping add fixed overhead outside the export buffer.
    limit = 3 * largest_session_size + 1024 * 1024
    print(
        f"raw_export_peak_bytes={peak} largest_session_event_bytes={largest_session_size} limit_bytes={limit}"
    )
    assert peak < limit


def test_raw_export_worker_removes_temporary_files(client, admin_headers, raw_export_files):
    run, _ = _seed_attempt_pair(client, admin_headers)
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/raw", headers=admin_headers)
    assert response.status_code == 200, response.text
    assert raw_export_files
    assert all(file.closed for file in raw_export_files)
    assert not Path(raw_export_files[0].name).exists()


@pytest.fixture
def raw_export_files(monkeypatch):
    from app.services import research_exports

    opened = []
    for name in ("NamedTemporaryFile", "TemporaryFile"):
        factory = getattr(research_exports, name)

        def tracked(*args, _factory=factory, **kwargs):
            file = _factory(*args, **kwargs)
            opened.append(file)
            return file

        monkeypatch.setattr(research_exports, name, tracked)
    yield opened
    for file in opened:
        file.close()


@pytest.mark.parametrize("fail_after_chunks", [0, 1])
def test_raw_export_stream_disconnect_removes_file(fail_after_chunks):
    from app.api.research_export_response import ResearchExportStreamingResponse
    from starlette.requests import ClientDisconnect

    file = NamedTemporaryFile(mode="w+b")
    path = Path(file.name)
    file.write(b"x" * 150_000)
    file.seek(0)
    response = ResearchExportStreamingResponse(file, filename="export.zip", size=150_000, sha256="a" * 64)
    chunks_sent = 0

    async def send(message):
        nonlocal chunks_sent
        if message["type"] == "http.response.body":
            if chunks_sent == fail_after_chunks:
                raise OSError("synthetic disconnected download")
            chunks_sent += 1

    async def receive():
        return {"type": "http.disconnect"}

    with pytest.raises(ClientDisconnect):
        asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send))
    assert file.closed
    assert not path.exists()


def test_derived_export_self_assessments(client, admin_headers) -> None:
    run, session_ids = _seed_derived_attempt_pair(client, admin_headers)
    for index, session_id in enumerate(session_ids, 1):
        session_repository.append_events(UUID(session_id), [{
            "event_type": "self_assessment_submitted",
            "payload": {"rating": index, "comment": "synthetic-comment" if index == 1 else None},
        }], producer="session_ingest")
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/derived", headers=admin_headers)
    assert response.status_code == 200, response.text
    with _archive(response) as archive:
        assert json.loads(archive.read("manifest.json"))["export_schema_version"] == "1.11"
        schemas = json.loads(archive.read("schema/records.json"))
        columns = schemas["self_assessment_responses"]["columns"]
        assert set(columns) == set(schemas["self_reflection_responses"]["columns"]) | {
            "attempt_index", "rating", "comment", "recorded_at",
        }
        assert schemas["self_assessment_responses"]["join_keys"] == ["session_id", "id"]
        rows = _jsonl(archive, "records/self_assessment_responses.jsonl")
        assert len(rows) == 2
        for index, session_id in enumerate(session_ids, 1):
            row = next(row for row in rows if row["session_id"] == session_id)
            assert set(row) == set(columns)
            assert row["attempt_index"] == index
            assert row["rating"] == index
            assert row["comment"] == ("synthetic-comment" if index == 1 else None)
            assert row["recorded_at"] == row["occurred_at"]
        event = json.loads(archive.read("schema/events.json"))["events"]["self_assessment_submitted"]
        assert event["privacy_class"] == "legacy_embedded_content"
        assert event["scoring_allowlisted"] is False
        assert event["scoring_eligible"] is False


def test_derived_export_preserves_two_box_reflection_and_usefulness(client, admin_headers) -> None:
    run, session_ids = _seed_derived_attempt_pair(client, admin_headers)
    reflection = {"attempt_index": 1, "did_well": "Exact strength.", "improve_next": "Exact next step."}
    reaction = {"usefulness": "moderately"}
    with SessionLocal.begin() as db:
        events = db.query(EventLogModel).filter(EventLogModel.session_id == session_ids[0]).all()
        for event in events:
            if event.event_type == "self_reflection_submitted":
                event.payload = reflection
            elif event.event_type == "feedback_reaction_submitted":
                event.payload = reaction
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/derived", headers=admin_headers)
    assert response.status_code == 200, response.text
    with _archive(response) as archive:
        reflections = _jsonl(archive, "records/self_reflection_responses.jsonl")
        assert [row["payload"] for row in reflections] == [reflection]
        reactions = _jsonl(archive, "records/reaction_responses.jsonl")
        assert next(row["payload"] for row in reactions if row["session_id"] == session_ids[0]) == reaction
        assert next(row["payload"] for row in reactions if row["session_id"] == session_ids[1]) == {
            "useful": "not_really", "comment": "Reaction answer 2",
        }


def test_feedback_instances_export_frozen_provenance_and_display_outcome(client, admin_headers):
    run, session_ids = _seed_derived_attempt_pair(client, admin_headers)
    instances = []
    for session_id in session_ids:
        instance_id = str(uuid4())
        instances.append(instance_id)
        session_repository.append_events(UUID(session_id), [{"event_type": "feedback_instance_served", "payload": {
            "instance_id": instance_id, "score_run_id": str(uuid4()), "content_sha256": "a" * 64,
            "scorer_version": "original-scorer", "copy_version": "release-1", "feedback_condition": "ai_feedback",
        }}], producer="session_lifecycle")
        session_repository.append_events(UUID(session_id), [{"event_type": "feedback_instance_displayed", "payload": {
            "instance_id": instance_id, "outcome": "failed", "displayed_at": "2026-09-01T01:00:00+00:00", "failure_code": "render_failed",
        }}], producer="session_ingest")
    session_repository.append_events(UUID(session_ids[0]), [{"event_type": "feedback_instance_displayed", "payload": {
        "instance_id": instances[0], "outcome": "displayed", "displayed_at": "2026-09-01T01:01:00+00:00",
    }}], producer="session_ingest")
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/derived", headers=admin_headers)
    assert response.status_code == 200, response.text
    with _archive(response) as archive:
        rows = {r["session_id"]: r for r in _jsonl(archive, "records/feedback_instances.jsonl")}
        assert rows[session_ids[0]]["displayed_at"] == "2026-09-01T01:01:00+00:00"
        assert rows[session_ids[1]]["displayed_at"] is None
        reactions = {r["session_id"]: r for r in _jsonl(archive, "records/reaction_responses.jsonl")}
        for session_id, instance_id in zip(session_ids, instances, strict=True):
            for row in (rows[session_id], reactions[session_id]):
                assert row["instance_id"] == instance_id
                assert row["content_sha256"] == "a" * 64
                assert row["scorer_version"] == "original-scorer"
                assert row["copy_version"] == "release-1"


@pytest.mark.parametrize("kind", ["raw", "derived"])
def test_research_attempt_version_comes_from_frozen_session(client, admin_headers, kind):
    import copy
    from app.repositories.runtime import case_repository
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    first = session_repository.get_session(UUID(session_ids[0]))
    frozen = copy.deepcopy(first.instrument_snapshot)
    frozen["task_family"].update(family_version=2, family_activated_at="2026-09-24T12:00:00+00:00")
    second = session_repository.get_session(UUID(session_ids[1]))
    historical = copy.deepcopy(second.instrument_snapshot)
    historical["task_family"].pop("family_version", None)
    historical["task_family"].pop("family_activated_at", None)
    # Frozen snapshots are immutable through the repository; rewrite the rows
    # directly to stand in for sessions launched before and after a re-activation.
    with SessionLocal() as db:
        db.get(SessionModel, str(first.id)).instrument_snapshot = frozen
        db.get(SessionModel, str(second.id)).instrument_snapshot = historical
        db.commit()
    family = case_repository.get_task_family(first.task_family_id)
    case_repository.save_task_family(family.model_copy(update={"version": 3}))
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/{kind}", headers=admin_headers)
    assert response.status_code == 200, response.text
    with _archive(response) as archive:
        groups = [json.loads(archive.read("manifest.json"))["sessions"]]
        if kind == "raw":
            groups.append(_jsonl(archive, "records/sessions.jsonl"))
        else:
            groups.extend(_jsonl(archive, f"records/{record}.jsonl")
                for record in ("cross_attempt_links", "participant_context"))
        for rows in groups:
            by_session = {row.get("session_id", row.get("id")): row for row in rows}
            assert by_session[session_ids[0]]["family_version"] == 2
            assert by_session[session_ids[0]]["family_activated_at"] == "2026-09-24T12:00:00+00:00"
            assert by_session[session_ids[1]]["family_version"] is None
            assert by_session[session_ids[1]]["family_activated_at"] is None
    assert session_repository.get_session(second.id).instrument_snapshot == historical
