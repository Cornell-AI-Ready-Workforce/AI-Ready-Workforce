"""steps_records against the research-export snapshot path of the lab (synthetic data only)."""

from __future__ import annotations

import hashlib
import shutil
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.engine_packet import render_packet

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.entities import FeedbackChatMessageModel, ScoreResultModel, ScoreRunModel
from app.models.events import EventLogModel
from app.models.workspace import (
    CandidateWorkspaceArtifactModel,
    CandidateWorkspaceArtifactRevisionModel,
    CandidateWorkspaceChangeSetModel,
    CandidateWorkspaceContextItemModel,
    CandidateWorkspaceMessageModel,
)
from app.repositories.runtime import session_repository
from app.schemas.score_protocols import ScoringProtocolRetiredError
from app.services import steps_records
from app.services.research_exports import build_derived_research_export, build_raw_research_export
from retired_rows import MOVES, RETIRED, column_value, detail, label
from helpers import create_frozen_session
from test_research_export_score_versions import _score_row
from test_score_protocols import ENGINE_SHA, record

NOW = datetime(2026, 11, 1, tzinfo=timezone.utc)
ORDER, LABEL = "Description, Delegation, Discernment, Diligence", "v1 (1 Nov 2026)"
REPORT = "check the venue capacity against the headcount before you send the final budget table"
CHAT = "split the costs per person and show the cheapest option first in the table"
SEED = "confirm the catering order with the hotel two days before the offsite starts"
QUOTE = "Plan the offsite for twelve people."
BRIEF = {
    "title": "Synthetic offsite",
    "objective": "Plan the offsite.",
    "primary_source": {"label": "request.md"},
    "deliverables": [{"key": "plan", "label": "Plan"}],
}
MOVES_REPORT = {
    "scorer_version": "1.0.0",
    "cards": [{"text": f"{REPORT}. Also {SEED}.", "quote": "Draft the plan for the offsite."}],
    "top_tip": {"text": "Keep the plan short."},
    "feedback_bundle": {"cards": [{"text": "bundle text the export drops"}]},
    "judge": {"confidence": 0.7, "level": 3},
}


def _workspace(db, sid, body, seed):
    ids = {name: str(uuid4()) for name in ("m1", "a1", "src", "plan", "r0", "r1", "r2", "c1", "q1")}
    common = dict(tenant_id="tenant_a", session_id=sid)
    submitted = [{"deliverable_key": "plan", "artifact_id": ids["plan"], "revision_id": ids["r2"]}]
    for position, kind, actor, payload in (
        (0, "session_started", "system", {}),
        (1, "workspace_message_appended", "candidate", {"message_id": ids["m1"]}),
        (2, "assistant_turn_started", "system", {"assistant_turn_id": "t1", "request_message_id": ids["m1"]}),
        (3, "assistant_changeset_prepared", "system", {"assistant_turn_id": "t1", "changeset_id": ids["c1"]}),
        (
            4,
            "changeset_applied",
            "system",
            {
                "changeset_id": ids["c1"],
                "status": "applied",
                "revisions": [{"revision_id": ids["r2"], "artifact_id": ids["plan"]}],
            },
        ),
        (5, "workspace_message_appended", "system", {"message_id": ids["a1"]}),
        (6, "assistant_turn_completed", "system", {"assistant_turn_id": "t1"}),
        (7, "context_added_to_chat", "candidate", {"context_item_id": ids["q1"], "source_kind": "artifact_revision",
                                                   "source_id": ids["src"], "source_revision_id": ids["r0"],
                                                   "segment_count": 1}),
        (600, "session_submitted", "candidate", {"source": "candidate_submit", "workspace_deliverables": submitted}),
    ):
        at = NOW + timedelta(seconds=position)
        db.add(
            EventLogModel(
                id=str(uuid4()),
                **common,
                event_type=kind,
                payload=payload,
                created_at=at,
                stream_position=position,
                occurred_at=at,
                schema_version="0.3",
                actor=actor,
                producer="candidate_workspace",
                trust_class="client_observed",
                producer_event_id=f"{sid}-{position}",
            )
        )
    for seq, (key, role, text) in enumerate(((("m1", "candidate", body)), ("a1", "assistant", "I drafted it.")), 1):
        db.add(
            CandidateWorkspaceMessageModel(
                message_id=ids[key],
                **common,
                role=role,
                body=text,
                metadata_json={},
                seq=seq,
                created_by_actor=role,
                created_at=NOW,
            )
        )
    for key, title, status in (("src", "sources/request.md", "source"), ("plan", "plan.md", "draft")):
        db.add(
            CandidateWorkspaceArtifactModel(
                artifact_id=ids[key],
                **common,
                artifact_type="text",
                title=title,
                status=status,
                created_by_actor="system",
                created_at=NOW,
            )
        )
    db.add(
        CandidateWorkspaceChangeSetModel(
            changeset_id=ids["c1"],
            **common,
            status="applied",
            summary="Drafted.",
            rationale="Asked.",
            operations=[],
            created_by_actor="assistant",
            created_at=NOW,
        )
    )
    db.flush()
    for key, artifact, reason, actor, content, parent, number in (
        ("r0", "src", "system_seed", "system", f"Plan the offsite for twelve people. {seed}", None, 1),
        ("r1", "plan", "import", "assistant", "Plan\nVenue\nBudget", None, 1),
        ("r2", "plan", "changeset_apply", "assistant", "Plan\nHall\nBudget", "r1", 2),
    ):
        db.add(
            CandidateWorkspaceArtifactRevisionModel(
                revision_id=ids[key],
                **common,
                artifact_id=ids[artifact],
                parent_revision_id=parent and ids[parent],
                revision_number=number,
                content=content,
                content_hash=hashlib.sha256(content.encode()).hexdigest(),
                metadata_json={},
                created_by_actor=actor,
                creation_reason=reason,
                created_from_changeset_id=ids["c1"] if reason == "changeset_apply" else None,
                created_at=NOW,
            )
        )
        db.flush()
    segment = {"text_node_id": "content", "start_utf16": 0, "end_utf16": len(QUOTE),
               "quote_sha256": hashlib.sha256(QUOTE.encode()).hexdigest()}
    db.add(
        CandidateWorkspaceContextItemModel(
            context_item_id=ids["q1"], **common, created_by_subject="synthetic", source_kind="artifact_revision",
            source_id=ids["src"], source_revision_id=ids["r0"], source_content_hash="synthetic", segments=[segment],
            created_at=NOW,
        )
    )


def _participant(db, run_id, family_id, sid, group, index, *, preview=False, tenant_id="tenant_a"):
    db.add(
        AssessmentParticipantModel(
            id=str(uuid4()),
            organization_id=tenant_id,
            run_id=run_id,
            task_family_id=family_id,
            is_preview=preview,
            session_id=sid,
            participant_label=f"Synthetic {index}",
            participant_email="synthetic.person@example.test",
            launch_token_hash=hashlib.sha256(sid.encode()).hexdigest(),
            launch_metadata={},
            attempt_group_id=group,
            attempt_index=index,
            attempt_role="single",
            launched_at=NOW,
            submitted_at=NOW,
            created_at=NOW,
            updated_at=NOW,
        )
    )


def _score(db, sid, *, protocol=MOVES, session_record=MOVES_REPORT, mode="live", current=True):
    run_id = str(uuid4())
    db.add(
        ScoreRunModel(
            id=run_id,
            tenant_id="tenant_a",
            session_id=sid,
            scorer_version=ENGINE_SHA,
            rubric_record_id="rubric-1",
            rubric_version="recovery_day_v1",
            status="completed",
            is_current=current,
            mode=mode,
        )
    )
    db.flush()
    db.add(
        _score_row(
            session_id=sid, run_id=run_id, protocol=protocol, session_record=session_record, scorer_version=ENGINE_SHA
        )
    )
    return run_id


@pytest.fixture
def pair(client, admin_headers):
    """Task 1 and Task 2 of one person, a preview Task 1 sibling, a Task 1 report and its feedback chat."""
    first = create_frozen_session(candidate_id="synthetic-1", status="scored", policy={"cowork_brief": BRIEF})
    sids = [str(first.id)]
    for index in (2, 3):
        other = first.model_copy(update={"id": uuid4(), "candidate_id": f"synthetic-{index}"})
        session_repository.save_session(other)
        sids.append(str(other.id))
    response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={"title": "S8 pair", "task_family_id": str(first.task_family_id),
              "policy": {"condition_assignment": "fixed", "feedback_condition": "ai_feedback"}},
    )
    assert response.status_code == 201, response.text
    run, group = response.json(), str(uuid4())
    t1, t2, preview = sids
    with SessionLocal.begin() as db:
        for sid, index, is_preview in ((t1, 1, False), (t2, 2, False), (preview, 1, True)):
            _participant(db, run["id"], str(first.task_family_id), sid, group, index, preview=is_preview)
        _workspace(db, t1, "Draft the plan for the offsite.", "Book the hall.")
        _workspace(db, t2, f"Please {REPORT} and also {CHAT} now. Then {SEED}.", SEED)
        _workspace(db, preview, "Preview session.", "Book the hall.")
        served_run = _score(db, t1)
        for role, text in (("assistant", CHAT), ("candidate", REPORT)):
            db.add(
                FeedbackChatMessageModel(
                    id=str(uuid4()),
                    tenant_id="tenant_a",
                    session_id=t1,
                    role=role,
                    text=text,
                    created_at=NOW,
                    status="delivered",
                )
            )
    return {"run": run["id"], "group": group, "t1": t1, "t2": t2, "preview": preview, "served_run": served_run}


def _lab(tmp_path, pair, sid):
    """What the lab read: a raw and derived export of the run, then packet_inputs_from_snapshot."""
    with build_raw_research_export(run_id=UUID(pair["run"]), tenant_id="tenant_a") as raw:
        with (tmp_path / "raw.zip").open("wb") as handle:
            shutil.copyfileobj(raw, handle)
    (tmp_path / "derived.zip").write_bytes(
        build_derived_research_export(run_id=UUID(pair["run"]), tenant_id="tenant_a")
    )
    return packet_inputs_from_snapshot(tmp_path, [sid], cohort=[pair["t1"], pair["t2"]])[sid]


def _packet(records, task1):
    return render_packet(records, dimension_order=ORDER, facts_label=LABEL, task1=task1).text


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _inputs(sid):
    return steps_records.steps_packet_inputs(tenant_id="tenant_a", session_id=sid)


def _refusal(sid, tenant_id="tenant_a"):
    with pytest.raises(steps_records.StepsRecordsError) as raised:
        steps_records.steps_packet_inputs(tenant_id=tenant_id, session_id=sid)
    return str(raised.value)


def _update(sid, model=AssessmentParticipantModel, **values):
    with SessionLocal.begin() as db:
        for row in db.query(model).filter(model.session_id == sid):
            for key, value in values.items():
                setattr(row, key, value)


def test_task1_packet_equals_the_lab_snapshot_packet(pair, tmp_path):
    lab_records, lab_context = _lab(tmp_path, pair, pair["t1"])
    records, context = _inputs(pair["t1"])
    assert context is None and lab_context is None
    assert records == lab_records
    assert (records.task, records.person_key) == (1, lab_records.person_key)
    assert len(records.artifact_revisions) == 3 and len(records.events) == 9
    assert len(records.workspace_context_items) == 1
    assert records.workspace_context_items[0]["consumed_by_request_message_id"] is None
    assert records.workspace_context_items[0]["removed_at"] is None
    assert _sha(_packet(records, None)) == _sha(_packet(lab_records, None))
    assert f"Person added sources/request.md to the chat\n\n```text\n{QUOTE}\n```" in _packet(records, None)


@pytest.mark.parametrize("protocol", RETIRED, ids=label)
def test_only_the_served_task1_row_is_read_and_a_retired_one_is_refused(pair, protocol):
    # L539: the served Task 1 is retired; a later non-current steps_v1 lab row does not stand in for it.
    with SessionLocal.begin() as db:
        db.query(ScoreResultModel).filter_by(score_run_id=pair["served_run"]).update(
            {"scoring_protocol": column_value(protocol)})
        _score(
            db,
            pair["t1"],
            protocol="steps_v1",
            session_record=record(lab_run_id="lab-1"),
            mode="lab_import",
            current=False,
        )
    with pytest.raises(ScoringProtocolRetiredError, match=f"^{detail(protocol)}$"):
        _inputs(pair["t2"])


def test_a_staff_preview_is_a_task1_of_its_own(pair):
    _update(pair["preview"], run_id=None, attempt_group_id=None, attempt_index=None)
    records, context = _inputs(pair["preview"])
    with SessionLocal() as db:
        participant = db.query(AssessmentParticipantModel).filter_by(session_id=pair["preview"]).one()
    assert (records.task, records.person_key, context) == (1, participant.id, None)


def test_a_single_attempt_session_is_a_task1_of_its_own(pair):
    # L538: a single-attempt run stores no attempt index or group; its only task is Task 1.
    _update(pair["t1"], attempt_group_id=None, attempt_index=None, attempt_role="single")
    records, context = _inputs(pair["t1"])
    with SessionLocal() as db:
        participant = db.query(AssessmentParticipantModel).filter_by(session_id=pair["t1"]).one()
    assert participant.run_id == pair["run"] and not participant.is_preview
    assert (records.task, records.person_key, context) == (1, participant.id, None)


@pytest.mark.parametrize(
    "change",
    [
        {"attempt_index": None, "attempt_role": "single"},
        {"attempt_group_id": None, "attempt_index": 1, "attempt_role": "single"},
        {"attempt_group_id": None, "attempt_index": 2, "attempt_role": "single"},
        {"attempt_group_id": None, "attempt_index": None, "attempt_role": "baseline_evidence"},
    ],
)
def test_a_half_set_attempt_is_refused(pair, change):
    _update(pair["t1"], **change)
    assert _refusal(pair["t1"]) == "steps_session_attempt_missing"


def test_a_task2_whose_only_task1_is_a_preview_is_refused(pair):
    _update(pair["t1"], is_preview=True)
    assert _refusal(pair["t2"]) == "steps_task1_session_not_unique"


def test_a_second_task1_session_is_refused(pair):
    _update(pair["preview"], is_preview=False)
    assert _refusal(pair["t2"]) == "steps_task1_session_not_unique"


@pytest.mark.parametrize(
    "change,code",
    [
        ({"is_current": False}, "steps_task1_report_missing"),
        ({"status": "running"}, "steps_task1_report_missing"),
    ],
)
def test_a_task2_without_a_served_task1_row_is_refused(pair, change, code):
    _update(pair["t1"], ScoreRunModel, **change)
    assert _refusal(pair["t2"]) == code


def test_a_served_steps_v1_task1_row_without_served_cards_is_refused(pair):
    _update(pair["t1"], ScoreRunModel, is_current=False)
    with SessionLocal.begin() as db:
        _score(db, pair["t1"], protocol="steps_v1", session_record=record())
    assert _refusal(pair["t2"]) == "steps_task1_cards_missing"


def test_two_served_task1_rows_are_refused(pair):
    # The database allows one current run per session; a second score row of that run is a second served row.
    with SessionLocal.begin() as db:
        db.add(
            _score_row(
                session_id=pair["t1"],
                run_id=pair["served_run"],
                protocol=MOVES,
                session_record=MOVES_REPORT,
                scorer_version=ENGINE_SHA,
            )
        )
    assert _refusal(pair["t2"]) == "served_score_ambiguous"


def test_unknown_other_tenant_and_attemptless_sessions_are_refused(pair):
    from app.services.org_directory import ensure_organization

    ensure_organization("tenant_b")
    assert _refusal(str(uuid4())) == "steps_session_participant_missing"
    assert _refusal(pair["t1"], tenant_id="tenant_b") == "steps_session_participant_missing"
    # A tenant_b Task 2 outside any run never pairs with the tenant_a Task 1 of the same attempt group.
    _update(pair["t1"], run_id=None)
    other = create_frozen_session(tenant_id="tenant_b", candidate_id="synthetic-b", status="scored")
    with SessionLocal.begin() as db:
        _participant(db, None, str(other.task_family_id), str(other.id), pair["group"], 2, tenant_id="tenant_b")
    assert _refusal(str(other.id), tenant_id="tenant_b") == "steps_task1_session_not_unique"
    _update(pair["t1"], attempt_index=None)
    assert _refusal(pair["t1"]) == "steps_session_attempt_missing"


def test_a_task_other_than_1_or_2_is_refused(pair):
    _update(pair["t2"], attempt_index=3)
    assert _refusal(pair["t2"]) == "steps_session_attempt_unsupported"


def test_a_failed_read_is_refused_with_its_cause(pair, monkeypatch):
    from app.services import research_exports

    def broken(row):
        raise research_exports.ResearchExportUnavailableError("scores")

    monkeypatch.setattr(research_exports, "_score_record", broken)
    with pytest.raises(steps_records.StepsRecordsError) as raised:
        _inputs(pair["t2"])
    assert str(raised.value) == "steps_records_unavailable"
    assert raised.value.__cause__.record_class == "scores"
