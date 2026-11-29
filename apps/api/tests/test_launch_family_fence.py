from __future__ import annotations

from uuid import UUID

from aiw_scoring.binding_resolution import shipped_pins
from sqlalchemy import func, select

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.sessions import SessionModel
from app.repositories.runtime import case_repository, session_repository
from app.schemas.score_protocols import ScoringBinding
from test_feedback_condition import _add_participant, _create_run

REFUSAL = {"detail": "launch_family_changed", "error_code": "launch_family_changed", "retryable": True}
PARTICIPANT_FIELDS = (
    "id",
    "feedback_condition",
    "attempt_group_id",
    "attempt_index",
    "attempt_role",
    "session_id",
    "launched_at",
    "launch_metadata",
    "source_pack_variant",
)


def _switch_after_first_read(monkeypatch) -> list[str]:
    read = case_repository.get_family_content
    reads: list[str] = []

    def read_then_switch(family_id, *, tenant_id):
        content = read(family_id, tenant_id=tenant_id)
        if not reads:
            # The open-runs switch commits after the caller read the family and before it inserts.
            switched = content.family.model_copy(deep=True)
            switched.flow_config.scoring_binding = ScoringBinding.model_validate(shipped_pins("study1"))
            switched.flow_config.scoring_protocol = "steps_v1"
            case_repository.save_task_family(switched)
        reads.append(str(family_id))
        return content

    monkeypatch.setattr(case_repository, "get_family_content", read_then_switch)
    return reads


def _unbound(family_id: str) -> str:
    # A retired protocol cannot launch (L541), so the switch under test binds an unbound steps_v1 family.
    family = case_repository.get_task_family(UUID(family_id))
    family.flow_config.scoring_binding = None
    case_repository.save_task_family(family)
    return family_id


def _participants(run_id: str) -> list[dict]:
    with SessionLocal() as db:
        rows = db.scalars(select(AssessmentParticipantModel).where(AssessmentParticipantModel.run_id == run_id))
        return [{field: getattr(row, field) for field in PARTICIPANT_FIELDS} for row in rows]


def _family_sessions(family_id: str) -> int:
    with SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(SessionModel).where(SessionModel.task_family_id == family_id))


def _assert_steps_snapshot(session_id: str):
    session = session_repository.get_session(session_id)
    assert session.instrument_snapshot["flow_config"]["scoring_protocol"] == "steps_v1"
    assert session.instrument_snapshot["flow_config"]["scoring_binding"] == shipped_pins("study1")
    return session


def test_a_launch_refuses_when_the_family_switches_after_its_read_and_the_retry_launches(
    client, admin_headers, monkeypatch
):
    run = _create_run(client, admin_headers, two_task=True)
    _unbound(run["task_family_id"])
    token = _add_participant(client, admin_headers, run["id"], 1)["start_url"].split("token=", 1)[1]
    before = _participants(run["id"])
    assert before[0]["feedback_condition"] is None and before[0]["attempt_group_id"] is not None
    reads = _switch_after_first_read(monkeypatch)

    refused = client.post("/v1/assessment-launch", json={"token": token})
    assert refused.status_code == 409, refused.text
    assert {key: refused.json()[key] for key in REFUSAL} == REFUSAL
    assert reads
    # Randomized assignment commits before the fenced insert; nothing else on the participant moves,
    # no Task 2 participant joins the attempt group and no session row exists.
    assigned = _participants(run["id"])[0]["feedback_condition"]
    assert assigned is not None
    assert _participants(run["id"]) == [{**before[0], "feedback_condition": assigned}]
    assert _family_sessions(run["task_family_id"]) == 0
    monkeypatch.undo()

    retried = client.post("/v1/assessment-launch", json={"token": token})
    assert retried.status_code == 201, retried.text
    session = _assert_steps_snapshot(retried.json()["session_id"])
    assert session.policy["feedback_condition"] == assigned
    assert _participants(run["id"])[0]["feedback_condition"] == assigned


def test_staff_session_creation_refuses_when_the_family_switches_after_its_read_and_the_retry_creates(
    client, admin_headers, monkeypatch
):
    family_id = _unbound(_create_run(client, admin_headers)["task_family_id"])
    body = {
        "task_family_id": family_id,
        "candidate_id": "candidate_1",
        "policy": {"workspace_runtime": "candidate_workspace", "raw_content_opt_in": False},
    }
    reads = _switch_after_first_read(monkeypatch)

    refused = client.post("/v1/sessions", headers=admin_headers, json=body)
    assert refused.status_code == 409, refused.text
    assert {key: refused.json()[key] for key in REFUSAL} == REFUSAL
    assert reads == [family_id]
    assert _family_sessions(family_id) == 0
    monkeypatch.undo()

    created = client.post("/v1/sessions", headers=admin_headers, json=body)
    assert created.status_code == 201, created.text
    _assert_steps_snapshot(created.json()["id"])
    assert _family_sessions(family_id) == 1
