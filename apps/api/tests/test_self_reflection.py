from __future__ import annotations

from datetime import timedelta
from uuid import UUID

import pytest

from app.core.security import issue_access_token
from app.events.scoring_evidence import SCORING_EVIDENCE_RULES
from app.services import assessment_runs as runs
from app.repositories.runtime import session_repository
from app.services.score_submission import get_submit_owned_live_score_job
from helpers import create_two_attempt_candidate_workspace_family, submit_self_assessment
from family_unit import attach_unit
from steps_served import serve_steps

# test_self_assessment, test_post_submit_polling, test_feedback_chat and test_feedback_chat_arm_audit import the scoring step as _score.
_score = serve_steps
from assessment_run_helpers import freeze_run_time


REFLECTION_KEYS = ("delegation", "description", "discernment", "diligence")
REFLECTION_DETAIL = (
    "I described the specific evidence and decisions that supported this reflection in "
    "enough detail for review."
)
NEXT_STEP_DETAIL = (
    "I identified the next concrete check I will perform and explained why it should "
    "improve the next task."
)


def _entries() -> list[dict[str, str]]:
    return [
        {
            "dimension_key": "diligence",
            "did_well": f"  I checked the source values. {REFLECTION_DETAIL}  ",
            "improve_next": (
                f"  I will record each check as I work. {NEXT_STEP_DETAIL}  "
            ),
        },
        {
            "dimension_key": "delegation",
            "did_well": f"I kept the final judgment. {REFLECTION_DETAIL}",
            "improve_next": (
                f"I will delegate smaller bounded steps. {NEXT_STEP_DETAIL}"
            ),
        },
        {
            "dimension_key": "discernment",
            "did_well": (
                f"I challenged one unsupported suggestion. {REFLECTION_DETAIL}"
            ),
            "improve_next": f"I will test every important claim. {NEXT_STEP_DETAIL}",
        },
        {
            "dimension_key": "description",
            "did_well": f"I named the intended audience. {REFLECTION_DETAIL}",
            "improve_next": f"I will add acceptance criteria. {NEXT_STEP_DETAIL}",
        },
    ]


def _answers() -> dict[str, str]:
    return {"did_well": "  " + REFLECTION_DETAIL + "  ", "improve_next": "  " + NEXT_STEP_DETAIL + "  "}


def _record_reaction(client, context) -> None:
    serve_steps(context["session_id"])
    response = client.post(
        f"/v1/assessment-sessions/{context['session_id']}/feedback-reaction",
        headers=context["headers"], json={"usefulness": "very"},
    )
    assert response.status_code == 201, response.text


def _launch_condition_session(
    client,
    admin_headers,
    monkeypatch,
    *,
    feedback_condition: str = "self_reflection",
    improvement_bonus: bool = False,
    attempt_keys: list[str] | None = None,
) -> dict:
    family = create_two_attempt_candidate_workspace_family()
    attach_unit(family.id)
    run = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "Self-reflection run",
            "task_family_id": str(family.id),
            "attempt_keys": attempt_keys,
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": feedback_condition,
                "improvement_bonus": improvement_bonus,
            },
        },
    )
    assert run.status_code == 201, run.text
    participant = client.post(
        f"/v1/assessment-runs/{run.json()['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Reflection Candidate",
            "participant_email": "reflection@example.test",
        },
    )
    assert participant.status_code == 201, participant.text
    launch = client.post(
        "/v1/assessment-launch",
        json={"token": participant.json()["start_url"].split("token=", 1)[1]},
    )
    assert launch.status_code == 201, launch.text
    candidate_headers = {"Authorization": f"Bearer {launch.json()['access_token']}"}
    acknowledged = client.post(
        f"/v1/sessions/{launch.json()['session_id']}/events",
        headers=candidate_headers,
        json={
            "events": [
                {
                    "event_type": "candidate_preflight_acknowledged",
                    "payload": {
                    },
                },
                {
                    "event_type": "preflight_completed",
                    "payload": {"source": "cowork_preflight"},
                },
            ]
        },
    )
    assert acknowledged.status_code == 202, acknowledged.text
    return {
        "run_id": run.json()["id"],
        "session_id": launch.json()["session_id"],
        "headers": candidate_headers,
    }


def _set_status(session_id: str, status: str = "submitted") -> None:
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    session_repository.save_session(session.model_copy(update={"status": status}))


def test_reflection_requires_each_answer_to_be_at_least_100_characters(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    submit_self_assessment(client, context["session_id"], context["headers"])
    endpoint = f"/v1/assessment-sessions/{context['session_id']}/self-reflection"
    for field in ("did_well", "improve_next"):
        too_short = client.post(endpoint, headers=context["headers"], json={
            **{"did_well": "x" * 100, "improve_next": "y" * 100}, field: " " + "x" * 99 + " ",
        })
        assert too_short.status_code == 422, too_short.text
    exact_minimum = client.post(endpoint, headers=context["headers"], json={
        "did_well": "x" * 100, "improve_next": "y" * 100,
    })
    assert exact_minimum.status_code == 201, exact_minimum.text


def test_reflection_get_and_post_record_answers_without_score(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    submit_self_assessment(client, context["session_id"], context["headers"])

    before = client.get(
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection",
        headers=context["headers"],
    )

    assert before.status_code == 200, before.text
    assert before.json()["feedback_condition"] == "self_reflection"
    assert before.json()["attempt_index"] == 1
    assert before.json()["recorded"] is False
    assert before.json()["recorded_at"] is None
    assert before.json()["reflection"] is None
    assert tuple(item["key"] for item in before.json()["dimensions"]) == REFLECTION_KEYS
    assert before.json()["next_attempt_session_id"] is None
    assert before.json()["next_attempt_label"] == "Start Task 2"
    assert before.json()["next_attempt_start_url"].startswith("/assessment/start?token=")

    recorded = client.post(
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection",
        headers=context["headers"],
        json=_answers(),
    )

    assert recorded.status_code == 201, recorded.text
    payload = recorded.json()
    assert payload["recorded"] is True
    assert payload["recorded_at"] is not None
    assert payload["reflection"] == {key: value.strip() for key, value in _answers().items()}
    assert payload["feedback_reaction_recorded"] is False
    assert payload["next_attempt_start_url"] == before.json()["next_attempt_start_url"]
    events = [
        event
        for event in session_repository.list_events(UUID(context["session_id"]))
        if event["event_type"] == "self_reflection_submitted"
    ]
    assert len(events) == 1
    assert events[0]["payload"] == {
        "attempt_index": 1,
        **payload["reflection"],
    }


def test_reflection_get_heals_missing_score_job_once(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    session = session_repository.get_session(UUID(context["session_id"]))
    assert session is not None
    freeze_run_time(
        monkeypatch,
        lambda: session.updated_at
        + timedelta(
            seconds=runs.ASSESSMENT_SCORE_HEAL_MIN_SUBMITTED_AGE_SECONDS
            + 1
        ),
    )
    endpoint = (
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection"
    )
    assert (
        get_submit_owned_live_score_job(
            "tenant_a",
            session_id=context["session_id"],
        )
        is None
    )

    first = client.get(endpoint, headers=context["headers"])
    first_job = get_submit_owned_live_score_job(
        "tenant_a",
        session_id=context["session_id"],
    )
    second = client.get(endpoint, headers=context["headers"])
    second_job = get_submit_owned_live_score_job(
        "tenant_a",
        session_id=context["session_id"],
    )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first_job is not None
    assert second_job is not None
    assert second_job.job_id == first_job.job_id


def test_second_reflection_post_conflicts(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    submit_self_assessment(client, context["session_id"], context["headers"])
    endpoint = f"/v1/assessment-sessions/{context['session_id']}/self-reflection"
    first = client.post(endpoint, headers=context["headers"], json=_answers())
    assert first.status_code == 201, first.text

    second = client.post(endpoint, headers=context["headers"], json=_answers())

    assert second.status_code == 409, second.text
    assert second.json()["detail"] == "self_reflection_already_recorded"


@pytest.mark.parametrize("payload", [
    {**_answers(), "entries": _entries()},
    {"did_well": "   ", "improve_next": NEXT_STEP_DETAIL},
    {"did_well": "x" * 2501, "improve_next": NEXT_STEP_DETAIL},
    {"did_well": REFLECTION_DETAIL, "improve_next": "x" * 2501},
])
def test_reflection_validates_two_bounded_answers(client, admin_headers, monkeypatch, payload) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    response = client.post(
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection",
        headers=context["headers"], json=payload,
    )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("method", ["get", "post"])
def test_treatment_session_accepts_reflection(
    client,
    admin_headers,
    monkeypatch,
    method,
) -> None:
    context = _launch_condition_session(
        client,
        admin_headers,
        monkeypatch,
        feedback_condition="ai_feedback",
    )
    _set_status(context["session_id"])
    if method == "post":
        submit_self_assessment(client, context["session_id"], context["headers"])
    request = getattr(client, method)
    kwargs = {"json": _answers()} if method == "post" else {}

    response = request(
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection",
        headers=context["headers"],
        **kwargs,
    )

    assert response.status_code == (201 if method == "post" else 200), response.text
    assert response.json()["feedback_condition"] == "ai_feedback"
    assert response.json()["recorded"] is (method == "post")


@pytest.mark.parametrize("method", ["get", "post"])
def test_active_control_task_one_requires_submission(
    client,
    admin_headers,
    monkeypatch,
    method,
) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    request = getattr(client, method)
    kwargs = {"json": _answers()} if method == "post" else {}

    response = request(
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection",
        headers=context["headers"],
        **kwargs,
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "session_not_submitted"


def test_control_task_two_launch_requires_both_records_then_inherits_condition(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    submit_self_assessment(client, context["session_id"], context["headers"])
    reflection = client.get(
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection",
        headers=context["headers"],
    )
    assert reflection.status_code == 200, reflection.text
    next_token = reflection.json()["next_attempt_start_url"].split("token=", 1)[1]

    gated = client.post("/v1/assessment-launch", json={"token": next_token})
    assert gated.status_code == 409, gated.text
    assert gated.json()["detail"] == "self_reflection_required"

    recorded = client.post(
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection",
        headers=context["headers"],
        json=_answers(),
    )
    assert recorded.status_code == 201, recorded.text
    blocked = client.post("/v1/assessment-launch", json={"token": next_token})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == "feedback_reaction_required"
    _record_reaction(client, context)
    launched = client.post("/v1/assessment-launch", json={"token": next_token})
    assert launched.status_code == 201, launched.text
    task_two = session_repository.get_session(UUID(launched.json()["session_id"]))
    assert task_two.policy["feedback_condition"] == "self_reflection"
    for path in (
        f"/v1/sessions/{context['session_id']}",
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection",
    ):
        revisited = client.get(path, headers=context["headers"])
        assert revisited.status_code == 200, revisited.text
        assert revisited.json()["next_attempt_session_id"] == str(task_two.id)
    resumed = client.post("/v1/assessment-launch", json={"token": next_token})
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["session_id"] == str(task_two.id)

    not_applicable = client.get(
        f"/v1/assessment-sessions/{task_two.id}/self-reflection",
        headers=context["headers"],
    )
    assert not_applicable.status_code == 409, not_applicable.text
    assert not_applicable.json()["detail"] == "self_reflection_not_applicable"


@pytest.mark.parametrize("score_exists", [False, True])
def test_control_task_one_debrief_withholds_before_score_ready_check(
    client,
    admin_headers,
    monkeypatch,
    score_exists,
) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    if score_exists:
        serve_steps(context["session_id"])

    response = client.get(
        f"/v1/assessment-sessions/{context['session_id']}/debrief",
        headers=context["headers"],
    )

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "feedback_withheld"


def test_control_task_two_debrief_is_served_in_full(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    submit_self_assessment(client, context["session_id"], context["headers"])
    reflection = client.post(
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection",
        headers=context["headers"],
        json=_answers(),
    )
    next_token = reflection.json()["next_attempt_start_url"].split("token=", 1)[1]
    _record_reaction(client, context)
    launched = client.post("/v1/assessment-launch", json={"token": next_token})
    assert launched.status_code == 201, launched.text
    task_two_id = launched.json()["session_id"]
    _set_status(task_two_id)
    serve_steps(task_two_id)
    submit_self_assessment(client, task_two_id, context["headers"])

    response = client.get(
        f"/v1/assessment-sessions/{task_two_id}/debrief",
        headers=context["headers"],
    )

    assert response.status_code == 200, response.text
    assert response.json()["feedback_condition"] == "self_reflection"
    assert response.json()["fluency_sections"]
    reaction = client.post(
        f"/v1/assessment-sessions/{task_two_id}/feedback-reaction",
        headers=context["headers"],
        json={"usefulness": "very"},
    )
    assert reaction.status_code == 201, reaction.text


@pytest.mark.parametrize("method", ["get", "post"])
def test_reflection_refuses_wrong_candidate_and_tenant(
    client,
    admin_headers,
    monkeypatch,
    method,
) -> None:
    from app.services.org_directory import ensure_organization

    context = _launch_condition_session(client, admin_headers, monkeypatch)
    _set_status(context["session_id"])
    ensure_organization("tenant_b")
    request = getattr(client, method)
    kwargs = {"json": _answers()} if method == "post" else {}

    for tenant_id, user_id in (
        ("tenant_a", "wrong-candidate"),
        ("tenant_b", "cross-tenant-candidate"),
    ):
        token = issue_access_token(role="candidate", user_id=user_id, tenant_id=tenant_id).access_token
        response = request(
            f"/v1/assessment-sessions/{context['session_id']}/self-reflection",
            headers={"Authorization": f"Bearer {token}"},
            **kwargs,
        )
        assert response.status_code == 404, response.text
        assert response.json()["detail"] == "assessment session not found"


def test_self_reflection_event_is_never_scoring_evidence() -> None:
    assert "self_reflection_submitted" not in SCORING_EVIDENCE_RULES


@pytest.mark.parametrize("improvement_bonus", [False, True])
def test_reflection_score_pending_then_ready(client, admin_headers, monkeypatch, improvement_bonus) -> None:
    context = _launch_condition_session(
        client, admin_headers, monkeypatch, improvement_bonus=improvement_bonus,
    )
    _set_status(context["session_id"])
    endpoint = f"/v1/assessment-sessions/{context['session_id']}/self-reflection"
    pending = client.get(endpoint, headers=context["headers"])
    assert pending.status_code == 200, pending.text
    assert pending.json()["improvement_bonus"] is improvement_bonus
    assert pending.json()["score_state"] == "pending"
    assert pending.json()["score_stage"] is None  # no score job row yet in this fixture
    assert pending.json()["overall_score_out_of_5"] is None
    assert pending.json()["score_error_detail"] is None
    serve_steps(context["session_id"])
    submit_self_assessment(client, context["session_id"], context["headers"])
    ready = client.get(endpoint, headers=context["headers"])
    assert ready.json()["score_state"] == "ready"
    assert ready.json()["score_stage"] is None
    assert ready.json()["overall_score_out_of_5"] == 4
    assert ready.json()["score_error_detail"] is None


def test_reflection_pending_score_reports_the_job_stage(client, admin_headers, monkeypatch) -> None:
    """The control wait card reuses the treatment stepper, so the status carries
    the score job's own stage while the job is running."""
    context = _launch_condition_session(client, admin_headers, monkeypatch, improvement_bonus=True)
    _set_status(context["session_id"])
    monkeypatch.setattr(runs, "_maybe_enqueue_score_heal", lambda **_kwargs: None)
    monkeypatch.setattr(runs, "_latest_score_job_for_session", lambda **_kwargs: {
        "status": "running", "job_type": "score", "result_payload": {"stage": "summarizing"},
    })
    response = client.get(
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection", headers=context["headers"],
    )
    assert response.status_code == 200, response.text
    assert response.json()["score_state"] == "pending"
    assert response.json()["score_stage"] == "summarizing"


def test_reflection_failed_score_exposes_sanitized_error(client, admin_headers, monkeypatch) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch, improvement_bonus=True)
    _set_status(context["session_id"])
    monkeypatch.setattr(runs, "_maybe_enqueue_score_heal", lambda **_kwargs: None)
    monkeypatch.setattr(runs, "_latest_score_job_for_session", lambda **_kwargs: {
        "status": "failed_permanent", "error_code": "provider_error",
        "error_detail": "private provider payload", "request_payload": {"request_id": "bonus-test"},
    })
    response = client.get(
        f"/v1/assessment-sessions/{context['session_id']}/self-reflection", headers=context["headers"],
    )
    assert response.status_code == 200, response.text
    assert response.json()["score_state"] == "failed"
    assert response.json()["score_stage"] is None
    assert response.json()["score_error_detail"] == "Scoring failed. Contact support with request ID: bonus-test."
    assert "private provider payload" not in response.text


def test_bonus_control_gate_requires_both_records_and_inherits_frozen_flag(
    client, admin_headers, monkeypatch,
) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch, improvement_bonus=True)
    _set_status(context["session_id"])
    submit_self_assessment(client, context["session_id"], context["headers"])
    endpoint = f"/v1/assessment-sessions/{context['session_id']}/self-reflection"
    initial = client.get(endpoint, headers=context["headers"])
    token = initial.json()["next_attempt_start_url"].split("token=", 1)[1]
    def launch():
        return client.post("/v1/assessment-launch", json={"token": token})

    assert launch().json()["detail"] == "self_reflection_required"
    recorded = client.post(endpoint, headers=context["headers"], json=_answers())
    assert recorded.status_code == 201, recorded.text
    pending = launch()
    assert pending.status_code == 409, pending.text
    assert pending.json()["detail"] == "feedback_reaction_required"
    changed = client.patch(
        f"/v1/assessment-runs/{context['run_id']}", headers=admin_headers,
        json={"policy": {"improvement_bonus": False}},
    )
    assert changed.status_code == 200, changed.text
    assert launch().json()["detail"] == "feedback_reaction_required"
    _record_reaction(client, context)
    launched = launch()
    assert launched.status_code == 201, launched.text
    assert session_repository.get_session(UUID(launched.json()["session_id"])).policy["improvement_bonus"] is True


@pytest.mark.parametrize("condition", ["ai_feedback", "ai_feedback_chat"])
@pytest.mark.parametrize("first_record", ["self-reflection", "feedback-reaction"])
def test_treatment_launch_needs_both_records(client, admin_headers, monkeypatch, first_record, condition) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch, feedback_condition=condition)
    _set_status(context["session_id"])
    serve_steps(context["session_id"])
    submit_self_assessment(client, context["session_id"], context["headers"])
    base = f"/v1/assessment-sessions/{context['session_id']}"
    debrief = client.get(f"{base}/debrief", headers=context["headers"])
    assert debrief.status_code == 200, debrief.text
    assert debrief.json()["feedback_instance_id"] is not None
    if condition == "ai_feedback_chat":
        # Opening a steps_v1 chat needs the session's evidence sources; test_steps_chat covers it.
        assert debrief.json()["feedback_chat"] == {"available": True, "opened": False}
    assert debrief.json()["improvement_bonus"] is False
    assert debrief.json()["self_reflection_recorded"] is False
    assert debrief.json()["self_reflection"] is None
    assert tuple(d["key"] for d in debrief.json()["self_reflection_dimensions"]) == REFLECTION_KEYS
    session_id = UUID(context["session_id"])
    session = session_repository.get_session(session_id)
    from app.services.feedback_instances import first_served_feedback
    feedback_shown = first_served_feedback(tenant_id=session.tenant_id, session_id=session_id)
    token = debrief.json()["next_attempt_start_url"].split("token=", 1)[1]
    def launch():
        return client.post("/v1/assessment-launch", json={"token": token})

    assert launch().json()["detail"] == "self_reflection_required"
    records = {"self-reflection": _answers(), "feedback-reaction": {"usefulness": "very"}}
    first = client.post(f"{base}/{first_record}", headers=context["headers"], json=records.pop(first_record))
    assert first.status_code == 201, first.text
    blocked = launch()
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == (
        "feedback_reaction_required" if first_record == "self-reflection" else "self_reflection_required"
    )
    endpoint, payload = next(iter(records.items()))
    second = client.post(f"{base}/{endpoint}", headers=context["headers"], json=payload)
    assert second.status_code == 201, second.text
    recorded_debrief = client.get(f"{base}/debrief", headers=context["headers"])
    assert recorded_debrief.json()["self_reflection_recorded"] is True
    assert recorded_debrief.json()["self_reflection"] == client.get(
        f"{base}/self-reflection", headers=context["headers"],
    ).json()["reflection"]
    assert first_served_feedback(tenant_id=session.tenant_id, session_id=session_id) == feedback_shown
    launched = launch()
    assert launched.status_code == 201, launched.text
    if condition == "ai_feedback_chat":
        assert client.get(f"{base}/debrief", headers=context["headers"]).json()["feedback_chat"] == {"available": False, "opened": False}


@pytest.mark.parametrize("condition", ["self_reflection", "ai_feedback"])
def test_old_reflection_status_and_debrief(client, admin_headers, monkeypatch, condition) -> None:
    context = _launch_condition_session(client, admin_headers, monkeypatch, feedback_condition=condition)
    _set_status(context["session_id"])
    serve_steps(context["session_id"])
    session_repository.append_events(UUID(context["session_id"]), [{
        "event_type": "self_reflection_submitted", "payload": {"attempt_index": 1, "entries": _entries()},
    }], producer="session_ingest")
    base = f"/v1/assessment-sessions/{context['session_id']}"
    response = client.get(f"{base}/self-reflection", headers=context["headers"])
    assert response.status_code == 200, response.text
    assert response.json()["recorded"] is True
    assert response.json()["reflection"] is None
    assert response.json()["feedback_reaction_recorded"] is False
    if condition == "ai_feedback":
        submit_self_assessment(client, context["session_id"], context["headers"])
    _record_reaction(client, context)
    assert client.get(f"{base}/self-reflection", headers=context["headers"]).json()["feedback_reaction_recorded"] is True
    debrief = client.get(f"{base}/debrief", headers=context["headers"])
    if condition == "ai_feedback":
        assert debrief.status_code == 200, debrief.text
        assert debrief.json()["self_reflection"] is None
        assert debrief.json()["self_reflection_recorded"] is True
    else:
        assert debrief.status_code == 409
        assert debrief.json()["detail"] == "feedback_withheld"
