from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from helpers import create_candidate_workspace_family

from app.events.envelope import Actor, SCHEMA_VERSION, StreamEvent, TrustClass
from app.services import cowork_brief, session_timebox
from app.repositories import session_clock
from app.core.workspace_errors import WorkspaceConflictError
from app.services.candidate_workspace import workspace_service
from app.services.cowork_brief import (
    cowork_deliverable_progress,
    select_cowork_deliverable_artifact,
    select_cowork_submission_deliverables,
)
from app.repositories.runtime import (
    case_repository,
    session_repository,
    source_pack_repository,
)
from app.repositories.store import store
from session_fixture_writes import save_session_in_status, submit_like_an_older_build


LINEAGE_CORRUPT_CODE = "candidate_workspace_artifact_lineage_corrupt"
INSTRUMENT_UNAVAILABLE_CODE = "candidate_workspace_instrument_unavailable"
INTEGRITY_DETAIL = (
    "Submission is unavailable due to a workspace data problem. "
    "Contact the program team."
)
MODE_UNSUPPORTED_CODE = "assistant_mode_unsupported_for_workspace_runtime"
MODE_UNSUPPORTED_DETAIL = (
    "Turning off the AI assistant is not supported for Candidate Workspace sessions."
)
def _assert_submit_409_body(
    response,
    *,
    error_code: str,
    detail: str,
) -> dict:
    assert response.status_code == 409
    payload = response.json()
    expected_keys = {"detail", "error_code", "error_detail", "request_id"}
    assert set(payload) == expected_keys
    assert payload["detail"] == detail
    assert payload["error_code"] == error_code
    assert payload["error_detail"] == error_code
    assert isinstance(payload["request_id"], str) and payload["request_id"]
    return payload


def _create_session(
    client,
    reviewer_headers,
    *,
    assessment_mode: bool = False,
    assessment_type: str | None = None,
    workspace_runtime: str | None = "candidate_workspace",
    deliverable_labels: dict[str, str] | None = None,
    family=None,
) -> dict:
    family = family or create_candidate_workspace_family()
    if deliverable_labels:
        case = case_repository.get_case(family.case_id)
        assert case is not None and case.source_pack_id is not None
        pack = source_pack_repository.get_pack(case.source_pack_id)
        assert pack is not None
        materials = []
        for material in pack.materials:
            key = material.metadata.get("deliverable")
            if key not in deliverable_labels:
                materials.append(material)
                continue
            materials.append(
                material.model_copy(
                    update={
                        "metadata": {
                            **material.metadata,
                            "deliverable_label": deliverable_labels[key],
                        }
                    }
                )
            )
        source_pack_repository.save_pack(
            pack.model_copy(update={"materials": materials})
        )
    policy = {
        "raw_content_opt_in": False,
    }
    if workspace_runtime is not None:
        policy["workspace_runtime"] = workspace_runtime
    if assessment_mode:
        policy["assessment_mode"] = "assessment"
    if assessment_type is not None:
        policy["assessment_type"] = assessment_type
    response = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": str(family.id),
            "candidate_id": "candidate_1",
            "policy": policy,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _active_deliverables(session_id: str) -> list[dict]:
    return [
        artifact
        for artifact in workspace_service.list_artifacts(session_id)
        if artifact["status"] == "active"
    ]


def _revise(artifact: dict, content) -> None:
    workspace_service.append_revision(
        artifact_id=artifact["artifact_id"],
        base_revision_id=artifact["latest_revision_id"],
        content=content,
        created_by_actor="candidate",
    )


def _select(
    client,
    candidate_headers,
    session_id: str,
    deliverable_key: str,
    artifact_id: str | None,
):
    return client.put(
        f"/v1/sessions/{session_id}/workspace/deliverables/{deliverable_key}/selection",
        headers=candidate_headers,
        json={"artifact_id": artifact_id},
    )


def _artifact_by_material_id(session_id: str, material_id: str) -> dict:
    for artifact in _active_deliverables(session_id):
        revision = artifact["latest_revision"]
        while revision["revision_number"] != 1:
            revision = workspace_service.get_revision(revision["parent_revision_id"])
        if revision["metadata"].get("material_id") == material_id:
            return artifact
    raise AssertionError(f"Missing active artifact for {material_id}")


def test_cowork_seeded_deliverable_selection_is_durable(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    action_plan = _artifact_by_material_id(session_id, "action_plan")

    initial = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )
    assert initial.status_code == 200, initial.text
    assert initial.json()["deliverables"] == [
        {
            "key": "action_plan",
            "label": "Action plan",
            "selected_artifact_id": action_plan["artifact_id"],
            "selected_artifact_title": action_plan["title"],
            "eligible_artifact_ids": [action_plan["artifact_id"]],
            "linked_elsewhere": [],
        },
        {
            "key": "stakeholder_note",
            "label": "Stakeholder note",
            "selected_artifact_id": _artifact_by_material_id(
                session_id, "stakeholder_note"
            )["artifact_id"],
            "selected_artifact_title": _artifact_by_material_id(
                session_id, "stakeholder_note"
            )["title"],
            "eligible_artifact_ids": [
                _artifact_by_material_id(session_id, "stakeholder_note")[
                    "artifact_id"
                ]
            ],
            "linked_elsewhere": [],
        },
    ]

    _revise(action_plan, "Candidate-authored action plan.")
    reloaded = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )
    assert reloaded.status_code == 200, reloaded.text
    assert reloaded.json()["deliverables"][0]["selected_artifact_id"] == (
        action_plan["artifact_id"]
    )
    selection_events = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "workspace_deliverable_selection_changed"
    ]
    assert selection_events[0]["payload"] == {
        "actor_type": "system",
        "artifact_id": action_plan["artifact_id"],
        "artifact_revision_id": action_plan["latest_revision_id"],
        "deliverable_key": "action_plan",
    }
    repeated = _select(
        client,
        candidate_headers,
        session_id,
        "action_plan",
        action_plan["artifact_id"],
    )
    assert repeated.status_code == 200, repeated.text
    repeated_again = _select(
        client,
        candidate_headers,
        session_id,
        "action_plan",
        action_plan["artifact_id"],
    )
    assert repeated_again.status_code == 200, repeated_again.text
    assert len(
        [
            event
            for event in session_repository.list_events(session_id)
            if event["event_type"] == "workspace_deliverable_selection_changed"
        ]
    ) == 3


def test_selection_cannot_change_after_interrupted_status_write(
    client, reviewer_headers, candidate_headers, monkeypatch,
):
    session_id = _create_session(client, reviewer_headers)["id"]
    plan = _artifact_by_material_id(session_id, "action_plan")
    email = _artifact_by_material_id(session_id, "stakeholder_note")
    _revise(plan, "Candidate-edited plan.")
    events_before = session_repository.list_events(session_id)
    original_append = session_repository.append_events

    def freeze_before_selection_append(session_id, events, **kwargs):
        if any(event["event_type"] == cowork_brief.WORKSPACE_DELIVERABLE_SELECTION_EVENT
               for event in events):
            session = session_repository.get_session(session_id)
            with monkeypatch.context() as patch:
                patch.setattr(session_repository, "submit", submit_like_an_older_build(session_repository.submit))
                with pytest.raises(RuntimeError, match="injected_crash_after_status_write"):
                    session_timebox._finalize_session(
                        session, tenant_id=session.tenant_id, source="run_closed_freeze",
                    )
            assert session_repository.get_session(session_id).status == "submitted"
        return original_append(session_id, events, **kwargs)

    monkeypatch.setattr(session_repository, "append_events", freeze_before_selection_append)
    response = client.put(
        f"/v1/sessions/{session_id}/workspace/deliverables/action_plan/selection",
        headers=candidate_headers,
        json={"artifact_id": None},
    )
    session = session_repository.get_session(session_id)
    assert session.status == "submitted"
    assert "Candidate-edited plan." in session.final_response
    assert not any(event["event_type"] == "session_submitted"
                   for event in session_repository.list_events(session_id))
    selected = cowork_brief.select_cowork_submission_snapshot(
        session.instrument_snapshot, session_id=session_id, tenant_id=session.tenant_id,
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "candidate_workspace_mutation_closed"
    assert session_repository.list_events(session_id) == events_before
    assert {item.artifact_id for item in selected} == {
        plan["artifact_id"], email["artifact_id"],
    }
    assert session.final_response == cowork_brief.render_cowork_submission(selected)


@pytest.mark.parametrize("initially_linked", [True, False])
def test_freeze_retries_selection_changed_before_status_write(
    client, reviewer_headers, candidate_headers, monkeypatch, initially_linked,
):
    session_id = _create_session(client, reviewer_headers)["id"]
    plan = _artifact_by_material_id(session_id, "action_plan")
    if not initially_linked:
        for key in ("action_plan", "stakeholder_note"):
            response = _select(client, candidate_headers, session_id, key, None)
            assert response.status_code == 200, response.text
    session = session_repository.get_session(session_id)
    original_submit = session_repository.submit
    revision_changed = []

    def change_selection_before_status_write(*args, **kwargs):
        response = _select(
            client, candidate_headers, session_id,
            "stakeholder_note" if initially_linked else "action_plan",
            None if initially_linked else plan["artifact_id"],
        )
        assert response.status_code == 200, response.text
        transition = original_submit(*args, **kwargs)
        revision_changed.append(transition.revision_changed)
        return transition

    with monkeypatch.context() as patch:
        patch.setattr(session_repository, "submit", change_selection_before_status_write)
        frozen = session_timebox._finalize_session(
            session, tenant_id=session.tenant_id, source="run_closed_freeze",
        )
    assert frozen is None
    assert revision_changed == [True]
    stored = session_repository.get_session(session_id)
    assert stored.status == session.status
    assert stored.final_response == session.final_response
    assert not any(
        event["event_type"] in {"session_submitted", "final_response_captured"}
        for event in session_repository.list_events(session_id)
    )

    frozen = session_timebox._finalize_session(
        stored, tenant_id=stored.tenant_id, source="run_closed_freeze",
    )
    assert frozen is not None
    submitted = next(
        event for event in session_repository.list_events(session_id)
        if event["event_type"] == "session_submitted"
    )
    assert [item["artifact_id"] for item in submitted["payload"]["workspace_deliverables"]] == [
        plan["artifact_id"],
    ]
    selected = cowork_brief.select_cowork_submission_snapshot(
        stored.instrument_snapshot, session_id=session_id, tenant_id=stored.tenant_id,
    )
    assert frozen.final_response == cowork_brief.render_cowork_submission(selected)
    assert session_repository.get_session(session_id).final_response == frozen.final_response


def test_candidate_workspace_submit_rejects_selection_changed_before_status_write(
    client, reviewer_headers, candidate_headers, monkeypatch,
):
    from app.api.v1.endpoints import sessions as sessions_endpoint

    session_id = _create_session(client, reviewer_headers)["id"]
    original_selection = sessions_endpoint.select_cowork_submission_deliverables
    before = session_repository.get_session(session_id)

    def unlink_after_selection(*args, **kwargs):
        selected = original_selection(*args, **kwargs)
        response = _select(client, candidate_headers, session_id, "stakeholder_note", None)
        assert response.status_code == 200, response.text
        return selected

    monkeypatch.setattr(
        sessions_endpoint, "select_cowork_submission_deliverables", unlink_after_selection,
    )
    response = client.post(
        f"/v1/sessions/{session_id}/submit", headers=candidate_headers, json={},
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "workspace_revision_changed_during_submit"
    stored = session_repository.get_session(session_id)
    assert stored.status == before.status
    assert stored.final_response == before.final_response
    assert not any(
        event["event_type"] in {"session_submitted", "final_response_captured"}
        for event in session_repository.list_events(session_id)
    )




def test_cowork_deliverable_selection_replaces_one_eligible_artifact_and_rejects_wrong_slot(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    action_plan = _artifact_by_material_id(session_id, "action_plan")
    stakeholder_note = _artifact_by_material_id(session_id, "stakeholder_note")
    origin = action_plan["latest_revision"]
    alternative = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type=action_plan["artifact_type"],
        title="alternative_action_plan.json",
        content=origin["content"],
        created_by_actor="candidate",
        metadata=origin["metadata"],
    )

    first = _select(
        client,
        candidate_headers,
        session_id,
        "action_plan",
        action_plan["artifact_id"],
    )
    replacement = _select(
        client,
        candidate_headers,
        session_id,
        "action_plan",
        alternative["artifact_id"],
    )
    assert first.status_code == 200, first.text
    assert replacement.status_code == 200, replacement.text
    assert replacement.json()["selected_artifact_id"] == alternative["artifact_id"]
    assert set(replacement.json()["eligible_artifact_ids"]) == {
        action_plan["artifact_id"],
        alternative["artifact_id"],
    }

    wrong_slot = _select(
        client,
        candidate_headers,
        session_id,
        "action_plan",
        stakeholder_note["artifact_id"],
    )
    assert wrong_slot.status_code == 409
    assert wrong_slot.json()["detail"] == (
        "candidate_workspace_deliverable_artifact_ineligible"
    )

    cleared = _select(
        client,
        candidate_headers,
        session_id,
        "action_plan",
        None,
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["selected_artifact_id"] is None


@pytest.fixture()
def unbound_deliverable(
    client,
    reviewer_headers,
):
    session_id = _create_session(client, reviewer_headers)["id"]
    session = session_repository.get_session(session_id)
    extra = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="document",
        title="extra.md",
        content="Assistant-created output.",
        created_by_actor="assistant",
    )
    return session, extra


def test_cowork_deliverable_selection_refuses_reused_artifact_before_writing(
    unbound_deliverable,
) -> None:
    session, extra = unbound_deliverable
    session_id = str(session.id)
    note = _artifact_by_material_id(session_id, "stakeholder_note")
    select_cowork_deliverable_artifact(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
        deliverable_key="action_plan",
        artifact_id=extra["artifact_id"],
    )
    events_before = session_repository.list_events(session_id)

    with pytest.raises(
        WorkspaceConflictError,
        match="^candidate_workspace_deliverable_artifact_ineligible$",
    ):
        select_cowork_deliverable_artifact(
            session.instrument_snapshot,
            session_id=session_id,
            tenant_id=session.tenant_id,
            deliverable_key="stakeholder_note",
            artifact_id=extra["artifact_id"],
        )
    assert session_repository.list_events(session_id) == events_before
    plan_row, note_row = cowork_deliverable_progress(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
    )
    assert plan_row["selected_artifact_id"] == extra["artifact_id"]
    assert extra["artifact_id"] in plan_row["eligible_artifact_ids"]
    assert note_row["selected_artifact_id"] == note["artifact_id"]
    assert extra["artifact_id"] not in note_row["eligible_artifact_ids"]
    assert note_row["linked_elsewhere"] == [{"artifact_id": extra["artifact_id"], "deliverable_key": "action_plan"}]
    assert plan_row["linked_elsewhere"] == []


def test_cowork_deliverable_selection_reports_lost_race(
    unbound_deliverable,
    monkeypatch,
) -> None:
    session, extra = unbound_deliverable
    session_id = str(session.id)
    note = _artifact_by_material_id(session_id, "stakeholder_note")

    def progress_before_competing_link(*args, **kwargs):
        rows = cowork_deliverable_progress(*args, **kwargs)
        monkeypatch.setattr(
            cowork_brief, "cowork_deliverable_progress", cowork_deliverable_progress
        )
        select_cowork_deliverable_artifact(
            session.instrument_snapshot,
            session_id=session_id,
            tenant_id=session.tenant_id,
            deliverable_key="action_plan",
            artifact_id=extra["artifact_id"],
        )
        return rows

    monkeypatch.setattr(
        cowork_brief, "cowork_deliverable_progress", progress_before_competing_link
    )
    with pytest.raises(
        WorkspaceConflictError,
        match="^candidate_workspace_deliverable_artifact_ineligible$",
    ):
        select_cowork_deliverable_artifact(
            session.instrument_snapshot,
            session_id=session_id,
            tenant_id=session.tenant_id,
            deliverable_key="stakeholder_note",
            artifact_id=extra["artifact_id"],
        )
    rows = cowork_deliverable_progress(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
    )
    assert [row["selected_artifact_id"] for row in rows] == [
        extra["artifact_id"], note["artifact_id"],
    ]
    cleared = select_cowork_deliverable_artifact(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
        deliverable_key="action_plan",
        artifact_id=None,
    )
    assert cleared["selected_artifact_id"] is None


def test_cowork_reused_selection_history_recovers_through_unlink_and_freeze(
    unbound_deliverable,
    monkeypatch,
) -> None:
    session, extra = unbound_deliverable
    session_id = str(session.id)
    note = _artifact_by_material_id(session_id, "stakeholder_note")
    select_cowork_deliverable_artifact(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
        deliverable_key="action_plan",
        artifact_id=extra["artifact_id"],
    )
    # Replay a conflicting event already persisted by the old link service.
    session_repository.append_events(
        session_id,
        [{
            "event_type": "workspace_deliverable_selection_changed",
            "payload": {
                "actor_type": "candidate",
                "deliverable_key": "stakeholder_note",
                "artifact_id": extra["artifact_id"],
                "artifact_revision_id": extra["latest_revision_id"],
            },
        }],
        producer="candidate_workspace",
    )

    rows = cowork_deliverable_progress(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
    )
    assert [row["selected_artifact_id"] for row in rows] == [
        extra["artifact_id"], note["artifact_id"],
    ]
    submitted = select_cowork_submission_deliverables(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
    )
    assert [item.artifact_id for item in submitted] == [
        extra["artifact_id"], note["artifact_id"],
    ]
    cleared = select_cowork_deliverable_artifact(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
        deliverable_key="stakeholder_note",
        artifact_id=None,
    )
    assert cleared["selected_artifact_id"] is None

    session_repository.save_session(session.model_copy(update={
        "policy": {**session.policy, "time_limit_minutes": 1},
    }))
    started_at = datetime.now(timezone.utc)
    session_repository.append_events(
        session_id,
        [{
            "event_type": "session_started",
            "occurred_at": started_at,
            "payload": {"source": "preflight_accepted"},
        }],
        producer="session_lifecycle",
    )
    monkeypatch.setattr(session_clock, "_now", lambda: started_at + timedelta(hours=1))
    frozen = session_timebox.freeze_expired_session_if_due(
        session_id, tenant_id=session.tenant_id,
    )
    assert frozen is not None and frozen.status == "submitted"
    assert extra["latest_revision"]["content"] in frozen.final_response
    submission_event = next(
        event for event in session_repository.list_events(session_id)
        if event["event_type"] == "session_submitted"
    )
    assert [
        item["artifact_id"] for item in submission_event["payload"]["workspace_deliverables"]
    ] == [extra["artifact_id"]]


def test_cowork_replaced_artifact_becomes_eligible_for_another_slot(
    unbound_deliverable,
) -> None:
    session, extra = unbound_deliverable
    session_id = str(session.id)
    plan = _artifact_by_material_id(session_id, "action_plan")
    note = _artifact_by_material_id(session_id, "stakeholder_note")
    select_cowork_deliverable_artifact(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
        deliverable_key="action_plan",
        artifact_id=extra["artifact_id"],
    )
    # The old conflict must be ignored before a later valid link can succeed.
    session_repository.append_events(
        session_id,
        [{
            "event_type": "workspace_deliverable_selection_changed",
            "payload": {
                "actor_type": "candidate",
                "deliverable_key": "stakeholder_note",
                "artifact_id": extra["artifact_id"],
                "artifact_revision_id": extra["latest_revision_id"],
            },
        }],
        producer="candidate_workspace",
    )
    select_cowork_deliverable_artifact(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
        deliverable_key="action_plan",
        artifact_id=plan["artifact_id"],
    )
    rows = cowork_deliverable_progress(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
    )
    assert rows[1]["selected_artifact_id"] == note["artifact_id"]
    assert extra["artifact_id"] in rows[1]["eligible_artifact_ids"]
    selected = select_cowork_deliverable_artifact(
        session.instrument_snapshot,
        session_id=session_id,
        tenant_id=session.tenant_id,
        deliverable_key="stakeholder_note",
        artifact_id=extra["artifact_id"],
    )
    assert selected["selected_artifact_id"] == extra["artifact_id"]


def test_candidate_cannot_spoof_deliverable_selection_through_generic_event_ingest(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    action_plan = _artifact_by_material_id(session_id, "action_plan")
    selection_events_before = [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "workspace_deliverable_selection_changed"
    ]

    response = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={
            "events": [
                {
                    "event_type": "workspace_deliverable_selection_changed",
                    "payload": {
                        "deliverable_key": "action_plan",
                        "artifact_id": action_plan["artifact_id"],
                        "artifact_revision_id": action_plan["latest_revision_id"],
                    },
                }
            ]
        },
    )

    assert response.status_code == 422
    assert [
        event
        for event in session_repository.list_events(session_id)
        if event["event_type"] == "workspace_deliverable_selection_changed"
    ] == selection_events_before


@pytest.mark.parametrize(
    "event_type",
    [
        "session_submitted",
        "candidate_workspace_submission_integrity_failed",
        "final_response_captured",
        "defense_session_created",
        "session_voided",
        "practice_session_launched",
    ],
)
def test_candidate_cannot_spoof_server_authored_lifecycle_event(
    client,
    reviewer_headers,
    candidate_headers,
    event_type: str,
) -> None:
    session = _create_session(client, reviewer_headers)

    response = client.post(
        f"/v1/sessions/{session['id']}/events",
        headers=candidate_headers,
        json={
            "events": [
                {
                    "event_type": event_type,
                    "payload": {
                        "source": "candidate_submit",
                        "workspace_deliverables": [],
                    },
                }
            ]
        },
    )

    assert response.status_code == 422
    assert not any(
        event["event_type"] == event_type
        for event in session_repository.list_events(session["id"])
    )


def test_deliverable_selection_rejects_reviewer_and_cross_session_artifact(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    first = _create_session(client, reviewer_headers)
    second = _create_session(client, reviewer_headers)
    first_action_plan = _artifact_by_material_id(first["id"], "action_plan")

    reviewer = client.put(
        f"/v1/sessions/{first['id']}/workspace/deliverables/action_plan/selection",
        headers=reviewer_headers,
        json={"artifact_id": first_action_plan["artifact_id"]},
    )
    assert reviewer.status_code == 403

    cross_session = _select(
        client,
        candidate_headers,
        second["id"],
        "action_plan",
        first_action_plan["artifact_id"],
    )
    assert cross_session.status_code == 404
    assert cross_session.json()["detail"] == "artifact_not_found"


def test_malformed_deliverable_selection_event_fails_closed(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    session_repository.append_events(
        session_id,
        [
            {
                "event_type": "workspace_deliverable_selection_changed",
                "payload": {
                    "actor_type": "candidate",
                    "deliverable_key": "action_plan",
                    "artifact_id": "not-a-valid-linked-artifact",
                },
            }
        ],
        producer="candidate_workspace",
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )
    assert response.status_code == 409
    assert response.json()["detail"] == LINEAGE_CORRUPT_CODE


def test_deliverable_selection_projection_rejects_non_candidate_event_actor(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    action_plan = _artifact_by_material_id(session_id, "action_plan")
    store.session_events.append_batch(
        session_id,
        [
            StreamEvent(
                event_type="workspace_deliverable_selection_changed",
                payload={
                    "actor_type": "candidate",
                    "deliverable_key": "action_plan",
                    "artifact_id": action_plan["artifact_id"],
                    "artifact_revision_id": action_plan["latest_revision_id"],
                },
                actor=Actor.SYSTEM,
                producer="session_lifecycle",
                trust_class=TrustClass.SERVER_AUTHORITATIVE,
                occurred_at=datetime.now(timezone.utc),
                schema_version=SCHEMA_VERSION,
                producer_event_id=uuid4().hex,
            )
        ],
    )

    response = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == LINEAGE_CORRUPT_CODE


@pytest.mark.parametrize(
    ("terminal_status", "expected_status"),
    [
        ("submitted", 409),
        ("scored", 409),
        ("void", 410),
        ("expired", 409),
        ("future_terminal", 409),
    ],
)
def test_candidate_event_ingest_rejects_closed_or_unknown_session_mutation(
    client,
    reviewer_headers,
    candidate_headers,
    terminal_status: str,
    expected_status: int,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    stored = session_repository.get_session(session_id)
    assert stored is not None
    save_session_in_status(
        stored.model_copy(update={"status": terminal_status})
    )
    before = session_repository.list_events(session_id)

    response = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={
            "events": [
                {
                    "event_type": "notice_acknowledged",
                    "payload": {"source": "post-submit mutation"},
                }
            ]
        },
    )

    assert response.status_code == expected_status
    if expected_status == 409:
        assert response.json()["detail"] == "candidate_session_mutation_closed"
    assert session_repository.list_events(session_id) == before


def test_candidate_workspace_submit_uses_only_selected_artifact_revisions(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    action_plan = _artifact_by_material_id(session_id, "action_plan")
    stakeholder_note = _artifact_by_material_id(session_id, "stakeholder_note")
    action_origin = action_plan["latest_revision"]
    alternative = workspace_service.create_artifact(
        session_id=session_id,
        artifact_type=action_plan["artifact_type"],
        title="unselected_action_plan.json",
        content=action_origin["content"],
        created_by_actor="candidate",
        metadata=action_origin["metadata"],
    )
    _revise(action_plan, "Selected action plan content.")
    _revise(alternative, "UNSELECTED ALTERNATIVE CONTENT.")
    _revise(stakeholder_note, "Selected stakeholder note content.")
    for key, artifact in (
        ("action_plan", action_plan),
        ("stakeholder_note", stakeholder_note),
    ):
        response = _select(
            client,
            candidate_headers,
            session_id,
            key,
            artifact["artifact_id"],
        )
        assert response.status_code == 200, response.text

    response = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "CLIENT-SUPPLIED CONTENT MUST NOT WIN."},
    )

    assert response.status_code == 200, response.text
    stored = store.sessions[session_id]
    assert "Selected action plan content." in stored["final_response"]
    assert "Selected stakeholder note content." in stored["final_response"]
    assert "UNSELECTED ALTERNATIVE CONTENT." not in stored["final_response"]
    assert "CLIENT-SUPPLIED CONTENT MUST NOT WIN." not in stored["final_response"]
    submitted_event = next(
        event
        for event in reversed(session_repository.list_events(session_id))
        if event["event_type"] == "session_submitted"
    )
    assert submitted_event["payload"]["workspace_deliverables"] == [
        {
            "artifact_id": action_plan["artifact_id"],
            "content_hash": workspace_service.get_artifact(
                action_plan["artifact_id"]
            )["latest_revision"]["content_hash"],
            "deliverable_key": "action_plan",
            "revision_id": workspace_service.get_artifact(
                action_plan["artifact_id"]
            )["latest_revision_id"],
        },
        {
            "artifact_id": stakeholder_note["artifact_id"],
            "content_hash": workspace_service.get_artifact(
                stakeholder_note["artifact_id"]
            )["latest_revision"]["content_hash"],
            "deliverable_key": "stakeholder_note",
            "revision_id": workspace_service.get_artifact(
                stakeholder_note["artifact_id"]
            )["latest_revision_id"],
        },
    ]


def test_candidate_workspace_submit_rejects_legacy_primary_deliverable_override(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    for artifact in _active_deliverables(session_id):
        _revise(artifact, f"Selected {artifact['title']} content.")
        key = artifact["latest_revision"]["metadata"]["material_id"]
        selected = _select(
            client,
            candidate_headers,
            session_id,
            key,
            artifact["artifact_id"],
        )
        assert selected.status_code == 200, selected.text
    legacy = client.post(
        f"/v1/sessions/{session_id}/deliverables",
        headers=candidate_headers,
        json={
            "content_markdown": "",
            "deliverable_type": "report",
            "content_json": {},
            "embedded_artifacts": [],
            "artifact_manifest": {},
        },
    )
    assert legacy.status_code == 409, legacy.text
    assert legacy.json()["detail"] == (
        "Candidate Workspace deliverables are selected from workspace outputs"
    )
    legacy_deliverable_id = uuid4()
    store.session_deliverables[legacy_deliverable_id] = {
        "id": str(legacy_deliverable_id),
        "session_id": session_id,
        "content_markdown": "",
        "content_json": {},
        "embedded_artifacts": [],
        "status": "draft",
    }

    response = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={
            "final_response": "ATTACKER BODY",
            "primary_deliverable_id": str(legacy_deliverable_id),
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Candidate Workspace submissions do not accept a primary deliverable"
    )
    assert store.sessions[session_id]["status"] == session["status"]
    assert store.sessions[session_id].get("final_response") != "ATTACKER BODY"


def test_candidate_workspace_submit_includes_untouched_seed_revision_and_hash(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(
        client,
        reviewer_headers,
        deliverable_labels={"action_plan": "Recommended next steps"},
    )
    session_id = session["id"]
    action_plan = workspace_service.get_artifact(
        _artifact_by_material_id(session_id, "action_plan")["artifact_id"]
    )

    response = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "Candidate submission."},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "submitted"
    submitted_event = next(
        event
        for event in reversed(session_repository.list_events(session_id))
        if event["event_type"] == "session_submitted"
    )
    action_plan_evidence = next(
        item
        for item in submitted_event["payload"]["workspace_deliverables"]
        if item["deliverable_key"] == "action_plan"
    )
    assert action_plan_evidence == {
        "artifact_id": action_plan["artifact_id"],
        "content_hash": action_plan["latest_revision"]["content_hash"],
        "deliverable_key": "action_plan",
        "revision_id": action_plan["latest_revision_id"],
    }
    assert action_plan["latest_revision"]["content"] in store.sessions[session_id][
        "final_response"
    ]


@pytest.mark.parametrize("selection_state", ["unlinked", "ineligible"])
def test_candidate_workspace_submit_refuses_missing_eligible_link_without_mutation(
    client,
    reviewer_headers,
    candidate_headers,
    selection_state,
) -> None:
    from app.services.score_submission import get_submit_owned_live_score_job
    from app.services.workers import touch_worker_heartbeat

    touch_worker_heartbeat("submit-test-worker")
    session_id = _create_session(client, reviewer_headers, assessment_mode=True)["id"]
    acknowledged = client.post(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        json={"events": [{"event_type": "candidate_preflight_acknowledged", "payload": {}}]},
    )
    assert acknowledged.status_code == 202, acknowledged.text
    plan = _artifact_by_material_id(session_id, "action_plan")
    if selection_state == "unlinked":
        cleared = _select(client, candidate_headers, session_id, "action_plan", None)
        assert cleared.status_code == 200, cleared.text
    else:
        store.candidate_workspace_artifacts[plan["artifact_id"]] = {
            **store.candidate_workspace_artifacts[plan["artifact_id"]],
            "status": "source",
        }
    before = session_repository.get_session(session_id)
    events_before = session_repository.list_events(session_id)

    response = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "Candidate submission."},
    )

    _assert_submit_409_body(
        response,
        error_code="candidate_workspace_deliverable_unlinked",
        detail="candidate_workspace_deliverable_unlinked",
    )
    assert session_repository.get_session(session_id) == before
    assert session_repository.list_events(session_id) == events_before
    assert get_submit_owned_live_score_job(before.tenant_id, session_id=session_id) is None
    editable = client.post(
        f"/v1/sessions/{session_id}/workspace/messages",
        headers=candidate_headers,
        json={"body": "I can still work after the refused submit."},
    )
    assert editable.status_code == 201, editable.text


def test_candidate_workspace_submit_refuses_duplicate_selection(
    unbound_deliverable, client, candidate_headers, monkeypatch,
) -> None:
    session, extra = unbound_deliverable
    # Replay already discards conflicting events. Construct its output to
    # exercise the final submit guard independently of that earlier defense.
    monkeypatch.setattr(cowork_brief, "_selection_projection", lambda _: {
        key: cowork_brief._WorkspaceDeliverableSelection(extra["artifact_id"], "candidate")
        for key in ("action_plan", "stakeholder_note")
    })
    with pytest.raises(
        cowork_brief.CoworkSubmissionGateError,
        match="^candidate_workspace_deliverable_duplicate$",
    ):
        select_cowork_submission_deliverables(
            session.instrument_snapshot, session_id=str(session.id), tenant_id=session.tenant_id,
        )
    events_before = session_repository.list_events(session.id)
    response = client.post(
        f"/v1/sessions/{session.id}/submit", headers=candidate_headers, json={},
    )
    _assert_submit_409_body(
        response,
        error_code="candidate_workspace_deliverable_duplicate",
        detail="candidate_workspace_deliverable_duplicate",
    )
    assert session_repository.get_session(session.id) == session
    assert session_repository.list_events(session.id) == events_before


def test_interrupted_freeze_refuses_broken_lineage(client, reviewer_headers, monkeypatch) -> None:
    session_id = _create_session(client, reviewer_headers)["id"]
    plan = _artifact_by_material_id(session_id, "action_plan")
    _revise(plan, "Candidate-edited plan.")
    session = session_repository.get_session(session_id)
    with monkeypatch.context() as patch:
        patch.setattr(session_repository, "submit", submit_like_an_older_build(session_repository.submit))
        with pytest.raises(RuntimeError, match="injected_crash_after_status_write"):
            session_timebox._finalize_session(session, tenant_id=session.tenant_id, source="run_closed_freeze")
    frozen = session_repository.get_session(session_id)
    monkeypatch.setattr(session_clock, "_now", lambda: frozen.updated_at + timedelta(minutes=2))
    events_before = session_repository.list_events(session_id)
    get_revision = workspace_service.get_revision

    def missing_seed(revision_id):
        if revision_id == plan["latest_revision_id"]:
            raise WorkspaceConflictError("revision_not_found")
        return get_revision(revision_id)

    monkeypatch.setattr(workspace_service, "get_revision", missing_seed)
    with pytest.raises(cowork_brief.CoworkSubmissionGateError) as exc_info:
        session_timebox._reconcile_interrupted_freeze(
            frozen, tenant_id=frozen.tenant_id, source="run_closed_freeze", require_expired=False,
        )
    assert exc_info.value.code == LINEAGE_CORRUPT_CODE
    assert session_repository.list_events(session_id) == events_before
    assert session_repository.get_session(session_id).final_response == frozen.final_response


@pytest.mark.parametrize("final_response", ["Saved non-cowork response.", session_timebox.EMPTY_ATTEMPT_FINAL_RESPONSE])
def test_interrupted_non_cowork_freeze_preserves_response(
    client, reviewer_headers, final_response,
) -> None:
    session_id = _create_session(client, reviewer_headers, workspace_runtime=None)["id"]
    session = session_repository.get_session(session_id).model_copy(update={
        "status": "submitted", "final_response": final_response,
        "updated_at": datetime.now(timezone.utc) - timedelta(minutes=2),
    })
    session_repository.save_session(session)
    assert session_timebox._reconcile_interrupted_freeze(
        session, tenant_id=session.tenant_id, source="run_closed_freeze", require_expired=False,
    ) == "reconciled"
    events = session_repository.list_events(session_id)
    submitted = next(event for event in events if event["event_type"] == "session_submitted")
    assert "workspace_deliverables" not in submitted["payload"]
    expected_text = "" if final_response == session_timebox.EMPTY_ATTEMPT_FINAL_RESPONSE else final_response
    assert submitted["payload"]["submission_length"] == len(expected_text)
    assert submitted["payload"]["empty_submission"] == (not expected_text)
    assert session_repository.get_session(session_id).final_response == final_response


@pytest.mark.parametrize("interrupted", [False, True], ids=["normal", "healed"])
def test_deadline_freeze_with_edited_plan_and_seed_email_captures_both_deliverables(
    client, reviewer_headers, monkeypatch, interrupted,
) -> None:
    family = create_candidate_workspace_family()
    case = case_repository.get_case(family.case_id)
    pack = source_pack_repository.get_pack(case.source_pack_id)
    # Use the Moves plan slot key with the existing two-draft fixture.
    source_pack_repository.save_pack(pack.model_copy(update={"materials": [
        material.model_copy(update={"metadata": {
            **material.metadata, "deliverable": "working_session_plan",
        }}) if material.id == "action_plan" else material
        for material in pack.materials
    ]}))
    session_id = _create_session(client, reviewer_headers, family=family)["id"]
    session = session_repository.get_session(session_id)
    session_repository.save_session(session.model_copy(update={
        "policy": {**session.policy, "time_limit_minutes": 30},
    }))
    plan = _artifact_by_material_id(session_id, "action_plan")
    email = _artifact_by_material_id(session_id, "stakeholder_note")
    _revise(plan, "Candidate-edited plan.")
    started_at = datetime.now(timezone.utc)
    session_repository.append_events(session_id, [{
        "event_type": "session_started", "occurred_at": started_at,
        "payload": {"source": "preflight_accepted"},
    }], producer="session_lifecycle")
    monkeypatch.setattr(session_clock, "_now", lambda: started_at + timedelta(minutes=33))

    if interrupted:
        with monkeypatch.context() as patch:
            patch.setattr(session_repository, "submit", submit_like_an_older_build(session_repository.submit))
            with pytest.raises(RuntimeError, match="injected_crash_after_status_write"):
                session_timebox.freeze_expired_session_if_due(session_id, tenant_id=session.tenant_id)
        frozen = session_repository.get_session(session_id)
        assert frozen.status == "submitted"
        assert not any(event["event_type"] == "session_submitted"
                       for event in session_repository.list_events(session_id))
        monkeypatch.setattr(session_clock, "_now", lambda: started_at + timedelta(minutes=35))
        session_timebox.freeze_expired_session_if_due(session_id, tenant_id=session.tenant_id)
    else:
        frozen = session_timebox.freeze_expired_session_if_due(session_id, tenant_id=session.tenant_id)

    assert frozen is not None and frozen.status == "submitted"
    events = session_repository.list_events(session_id)
    submitted = next(event for event in events if event["event_type"] == "session_submitted")
    assert len(submitted["payload"]["workspace_deliverables"]) == 2
    plan = workspace_service.get_artifact(plan["artifact_id"])
    assert sorted(submitted["payload"]["workspace_deliverables"], key=lambda item: item["deliverable_key"]) == [
        {"deliverable_key": key, "artifact_id": artifact["artifact_id"],
         "revision_id": artifact["latest_revision_id"],
         "content_hash": artifact["latest_revision"]["content_hash"]}
        for key, artifact in (("stakeholder_note", email), ("working_session_plan", plan))
    ]
    assert submitted["payload"]["submission_length"] == len(frozen.final_response)
    assert session_repository.get_session(session_id).final_response == frozen.final_response
    captured = next(event for event in events if event["event_type"] == "final_response_captured")
    assert captured["payload"] == {
        "store": "sessions", "key": session_id, "field": "final_response",
        "content_length": len(frozen.final_response),
    }
    assert plan["latest_revision"]["content"] == "Candidate-edited plan."


def test_candidate_workspace_submit_rejects_broken_required_lineage(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    artifacts = _active_deliverables(session_id)
    for artifact in artifacts:
        _revise(artifact, f"Candidate revision for {artifact['title']}.")
        material_id = artifact["latest_revision"]["metadata"]["material_id"]
        selected = _select(
            client,
            candidate_headers,
            session_id,
            material_id,
            artifact["artifact_id"],
        )
        assert selected.status_code == 200, selected.text
    broken = workspace_service.get_artifact(artifacts[0]["artifact_id"])
    latest_revision_id = broken["latest_revision_id"]
    latest_revision = store.candidate_workspace_artifact_revisions[
        latest_revision_id
    ]
    store.candidate_workspace_artifact_revisions[latest_revision_id] = {
        **latest_revision,
        "parent_revision_id": None,
    }

    response = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "Candidate submission."},
    )

    _assert_submit_409_body(
        response,
        error_code=LINEAGE_CORRUPT_CODE,
        detail=INTEGRITY_DETAIL,
    )

    events = client.get(
        f"/v1/sessions/{session_id}/events",
        headers=reviewer_headers,
        params={"event_type": "candidate_workspace_submission_integrity_failed"},
    )
    assert events.status_code == 200
    assert events.json()["total"] == 1
    assert events.json()["items"][0]["payload"] == {
        "error_code": LINEAGE_CORRUPT_CODE,
        "integrity_reason": "artifact_lineage_broken",
    }
    stored_events = session_repository.list_events(session_id)
    assert stored_events[-1]["actor"] == "system"


def test_candidate_workspace_submit_reports_absent_instrument_separately(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    stored = store.sessions[session_id]
    store.sessions[session_id] = {
        **stored,
        "instrument_snapshot": {},
    }

    response = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "Candidate submission."},
    )

    _assert_submit_409_body(
        response,
        error_code=INSTRUMENT_UNAVAILABLE_CODE,
        detail=INTEGRITY_DETAIL,
    )


def test_candidate_workspace_submit_reports_malformed_instrument_as_integrity_failure(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    stored = store.sessions[session_id]
    store.sessions[session_id] = {
        **stored,
        "instrument_snapshot": {"snapshot_version": "1.0"},
    }

    response = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "Candidate submission."},
    )

    _assert_submit_409_body(
        response,
        error_code=LINEAGE_CORRUPT_CODE,
        detail=INTEGRITY_DETAIL,
    )
    events = client.get(
        f"/v1/sessions/{session_id}/events",
        headers=reviewer_headers,
        params={"event_type": "candidate_workspace_submission_integrity_failed"},
    )
    assert events.status_code == 200
    assert events.json()["items"][0]["payload"]["integrity_reason"] == (
        "malformed_instrument_snapshot"
    )


def test_cowork_progress_and_submit_group_materials_by_deliverable_key(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    family = create_candidate_workspace_family()
    case = case_repository.get_case(family.case_id)
    assert case is not None and case.source_pack_id is not None
    pack = source_pack_repository.get_pack(case.source_pack_id)
    assert pack is not None
    materials = []
    for material in pack.materials:
        if material.id == "stakeholder_note":
            materials.append(
                material.model_copy(
                    update={
                        "metadata": {
                            **material.metadata,
                            "deliverable": "action_plan",
                            "deliverable_label": "Action plan",
                        }
                    }
                )
            )
        else:
            materials.append(material)
    source_pack_repository.save_pack(pack.model_copy(update={"materials": materials}))
    variant = family.variants[0].model_copy(update={"deliverables": ["action_plan"]})
    case_repository.save_task_family(
        family.model_copy(update={"variants": [variant]})
    )

    created = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": str(family.id),
            "candidate_id": "candidate_1",
            "policy": {
                "raw_content_opt_in": False,
                "workspace_runtime": "candidate_workspace",
            },
        },
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]
    selected_artifact = _active_deliverables(session_id)[0]
    _revise(selected_artifact, "Candidate-authored revision.")
    selected = _select(
        client,
        candidate_headers,
        session_id,
        "action_plan",
        selected_artifact["artifact_id"],
    )
    assert selected.status_code == 200, selected.text

    progress = client.get(
        f"/v1/sessions/{session_id}/workspace/progress",
        headers=candidate_headers,
    )
    assert progress.status_code == 200, progress.text
    assert progress.json()["deliverables"] == [
        {
            "key": "action_plan",
            "label": "Action plan",
            "selected_artifact_id": selected_artifact["artifact_id"],
            "selected_artifact_title": selected_artifact["title"],
            "eligible_artifact_ids": [
                artifact["artifact_id"]
                for artifact in _active_deliverables(session_id)
            ],
            "linked_elsewhere": [],
        },
    ]

    response = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "Candidate submission."},
    )
    assert response.status_code == 200, response.text


def test_pro_intake_signal_does_not_enable_cowork_without_runtime(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(
        client,
        reviewer_headers,
        assessment_type="pro_intake_kickoff_v1",
        workspace_runtime=None,
    )

    progress = client.get(
        f"/v1/sessions/{session['id']}/workspace/progress",
        headers=candidate_headers,
    )

    assert progress.status_code == 200, progress.text
    assert progress.json()["deliverables"] == []


def test_cowork_session_rejects_assessment_no_ai_mode_flip(
    client,
    reviewer_headers,
) -> None:
    session = _create_session(
        client,
        reviewer_headers,
        assessment_type="pro_intake_kickoff_v1",
        workspace_runtime="candidate_workspace",
    )

    response = client.post(
        f"/v1/sessions/{session['id']}/mode",
        headers=reviewer_headers,
        json={"mode": "assessment_no_ai"},
    )

    assert response.status_code == 409
    assert response.json()["error_code"] == MODE_UNSUPPORTED_CODE
    assert response.json()["error_detail"] == MODE_UNSUPPORTED_CODE
    assert response.json()["detail"] == MODE_UNSUPPORTED_DETAIL


def test_candidate_workspace_submit_accepts_all_required_candidate_revisions(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    for artifact in _active_deliverables(session_id):
        _revise(artifact, f"Candidate revision for {artifact['title']}.")
        material_id = artifact["latest_revision"]["metadata"]["material_id"]
        selected = _select(
            client,
            candidate_headers,
            session_id,
            material_id,
            artifact["artifact_id"],
        )
        assert selected.status_code == 200, selected.text

    response = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "Candidate submission."},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "submitted"


def test_candidate_workspace_submit_rejects_revision_saved_after_selection(
    client,
    reviewer_headers,
    candidate_headers,
    monkeypatch,
) -> None:
    from app.api.v1.endpoints import sessions as sessions_endpoint

    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    for artifact in _active_deliverables(session_id):
        _revise(artifact, f"Candidate revision for {artifact['title']}.")
        material_id = artifact["latest_revision"]["metadata"]["material_id"]
        selected = _select(
            client,
            candidate_headers,
            session_id,
            material_id,
            artifact["artifact_id"],
        )
        assert selected.status_code == 200, selected.text

    original_selection = sessions_endpoint.select_cowork_submission_deliverables

    def save_after_selection(*args, **kwargs):
        selected_deliverables = original_selection(*args, **kwargs)
        raced_artifact = workspace_service.get_artifact(
            selected_deliverables[0].artifact_id
        )
        workspace_service.append_revision(
            artifact_id=raced_artifact["artifact_id"],
            base_revision_id=raced_artifact["latest_revision_id"],
            content="Candidate save that raced with submission.",
            created_by_actor="candidate",
        )
        return selected_deliverables

    monkeypatch.setattr(
        sessions_endpoint,
        "select_cowork_submission_deliverables",
        save_after_selection,
    )

    response = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "Candidate submission."},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "workspace_revision_changed_during_submit"
    stored = session_repository.get_session(session_id)
    assert stored is not None
    assert stored.status != "submitted"
    assert all(
        event["event_type"] != "session_submitted"
        for event in session_repository.list_events(session_id)
    )


@pytest.mark.parametrize("terminal_status", ["submitted", "scored"])
def test_candidate_workspace_submit_is_idempotent_after_terminal_submission(
    client,
    reviewer_headers,
    candidate_headers,
    terminal_status: str,
) -> None:
    session = _create_session(client, reviewer_headers)
    session_id = session["id"]
    for artifact in _active_deliverables(session_id):
        _revise(artifact, f"Candidate revision for {artifact['title']}.")
        material_id = artifact["latest_revision"]["metadata"]["material_id"]
        selected = _select(
            client,
            candidate_headers,
            session_id,
            material_id,
            artifact["artifact_id"],
        )
        assert selected.status_code == 200, selected.text
    first = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "Ignored Candidate Workspace body."},
    )
    assert first.status_code == 200, first.text
    stored = session_repository.get_session(session_id)
    assert stored is not None
    if terminal_status == "scored":
        session_repository.save_session(
            stored.model_copy(update={"status": "scored"})
        )
    frozen = session_repository.get_session(session_id)
    assert frozen is not None
    before_events = session_repository.list_events(session_id)

    repeated = client.post(
        f"/v1/sessions/{session_id}/submit",
        headers=candidate_headers,
        json={"final_response": "ATTACKER BODY MUST NOT REPLACE THE SNAPSHOT."},
    )

    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["status"] == terminal_status
    after = session_repository.get_session(session_id)
    assert after is not None
    assert after.final_response == frozen.final_response
    assert session_repository.list_events(session_id) == before_events


def test_non_candidate_workspace_submission_behavior_is_unchanged(
    client,
    reviewer_headers,
    candidate_headers,
) -> None:
    family = create_candidate_workspace_family()
    created = client.post(
        "/v1/sessions",
        headers=reviewer_headers,
        json={
            "task_family_id": str(family.id),
            "candidate_id": "candidate_1",
            "policy": {"raw_content_opt_in": False},
        },
    )
    assert created.status_code == 201, created.text

    response = client.post(
        f"/v1/sessions/{created.json()['id']}/submit",
        headers=candidate_headers,
        json={"final_response": "Candidate submission."},
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "submitted"


def test_submission_text_renders_a_document_deliverable_as_markdown() -> None:
    memo = {
        "schema_version": "document_v1",
        "presentation_type": "document",
        "presentation": {},
        "blocks": [
            {"block_id": "memo-0", "block_type": "heading", "text": "Support decision memo",
             "attributes": {"level": 1}, "marks": []},
            {"block_id": "memo-0-body", "block_type": "paragraph", "text": "Refund A-12 today.",
             "attributes": {}, "marks": [{"type": "bold", "start_utf16": 0, "end_utf16": 6}]},
        ],
    }
    deliverable = cowork_brief.SelectedCoworkDeliverable(
        key="decision_memo", label="Decision memo", artifact_id="a", artifact_title="templates/decision_memo.md",
        revision_id="r", content_hash="h", content=memo, format="document_v1",
    )

    assert cowork_brief.render_cowork_submission([deliverable]) == (
        "## Deliverable: Decision memo\n\n### Artifact: templates/decision_memo.md\n\n"
        "# Support decision memo\n\n**Refund** A-12 today."
    )


def test_candidate_workspace_submit_projects_deck_as_markdown(client, reviewer_headers, candidate_headers):
    session = _create_session(client, reviewer_headers)
    session_id = session['id']
    raw = (Path(__file__).resolve().parents[1] / 'fixtures/deck_v1/sample.html').read_text()
    deck = workspace_service.create_artifact(
        session_id=session_id, artifact_type='html', title='workforce.html', content=raw,
        created_by_actor='assistant', status='active', metadata={'content_mode': 'deck_html_v1'},
    )
    selected = _select(client, candidate_headers, session_id, 'action_plan', deck['artifact_id'])
    assert selected.status_code == 200, selected.text
    response = client.post(
        f'/v1/sessions/{session_id}/submit', headers=candidate_headers, json={'final_response': ''},
    )
    assert response.status_code == 200, response.text
    rendered = store.sessions[session_id]['final_response']
    assert '## Slide 1: Q3 workforce plan' in rendered
    assert '<' not in rendered and 'data-id' not in rendered
    assert workspace_service.get_artifact(deck['artifact_id'])['latest_revision']['content'] == raw
