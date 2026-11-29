from __future__ import annotations

import csv
import io
from dataclasses import replace
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.db.router import TenantRoutingError
from app.db.session import SessionLocal
from app.models.entities import ScoreResultModel
from app.schemas.contracts import Interpretation, PilotFindingsNarrative, Report
from app.services import cohort_report
from app.services.exporting import PROHIBITED_EXPORT_FIELDS
from app.repositories.runtime import session_repository
from helpers import (
    create_frozen_session, create_two_attempt_candidate_workspace_family, persist_scored_result, steps_score,
    submit_self_assessment,
)
from session_fixture_writes import save_session_in_status


DIMENSION_EXPORT_COLUMNS = {
    "delegation_score",
    "description_score",
    "discernment_score",
    "diligence_score",
    "adaptive_flexibility_score",
    "deliver_score",
}
PARTICIPANT_EXPORT_CSV_HEADER = [
    "run_id",
    "run_title",
    "task_family_id",
    "attempt_keys",
    "run_status",
    "participant_id",
    "attempt_group_id",
    "attempt_index",
    "attempt_role",
    "source_session_id",
    "source_pack_variant",
    "feedback_condition",
    "task1_overall_5dim",
    "task2_overall_5dim",
    "bonus_status",
    "participant_status",
    "launch_status",
    "launch_error_code",
    "launch_error_detail",
    "launch_expires_at",
    "completion_status",
    "score_available",
    "role",
    "unit",
    "function",
    "domain_familiarity",
    "ai_use_frequency",
    "task_familiarity",
    "delegation_score",
    "description_score",
    "discernment_score",
    "diligence_score",
    "adaptive_flexibility_score",
    "deliver_score",
    "event_coverage",
    "missing_event_groups",
    "last_error_code",
    "last_error_detail",
    "session_id",
    "score_job_id",
    "launched_at",
    "preflight_acknowledged_at",
    "submitted_at",
    "scored_at",
    "inter_rater_agreement",
    "human_vs_model_agreement",
    "hvm_compared_dimensions",
    "hvm_excluded_dimensions",
    "private_debrief_path",
    "internal_report_path",
    "task1_overall_shown",
    "task2_overall_shown",
    "scoring_protocol",
    *(f"task{index}_{key}_level" for index in (1, 2) for key in ("delegation", "description", "discernment", "diligence")),
    "score_status",
]
EVENT_EXPORT_CSV_HEADER = [
    "run_id",
    "session_id",
    "event_type",
    "stream_position",
    "occurred_at",
    "schema_version",
    "actor",
]


def _authored_sections(count: int) -> list[dict[str, str]]:
    return [
        {
            "heading": f"Test section {index}",
            "body": f"Test-only authored finding {index}.",
        }
        for index in range(1, count + 1)
    ]


def test_pilot_findings_contract_requires_exactly_five_authored_sections() -> None:
    narrative = PilotFindingsNarrative(sections=_authored_sections(5))

    assert len(narrative.sections) == 5
    with pytest.raises(ValidationError):
        PilotFindingsNarrative(sections=_authored_sections(4))
    with pytest.raises(ValidationError):
        PilotFindingsNarrative(sections=_authored_sections(6))


def test_assessment_run_round_trips_optional_static_pilot_findings(
    client,
    admin_headers,
) -> None:
    seeded = create_frozen_session()
    sections = _authored_sections(5)

    response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "R-5 authored findings contract",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
                "pilot_findings": {"sections": sections},
            },
        },
    )

    assert response.status_code == 201, response.text
    assert response.json()["policy"]["pilot_findings"] == {"sections": sections}
    dashboard = client.get(
        f"/v1/assessment-runs/{response.json()['id']}",
        headers=admin_headers,
    )
    assert dashboard.status_code == 200, dashboard.text
    assert dashboard.json()["run"]["policy"]["pilot_findings"] == {
        "sections": sections
    }


def _create_scored_run(client, admin_headers, monkeypatch) -> tuple[dict, str]:
    seeded = create_frozen_session()
    run_response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "R-5 export test run",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert run_response.status_code == 201, run_response.text
    run = run_response.json()
    participant_response = client.post(
        f"/v1/assessment-runs/{run['id']}/participants",
        headers=admin_headers,
        json={
            "participant_label": "Must not export",
            "participant_email": "must-not-export@example.test",
        },
    )
    assert participant_response.status_code == 201, participant_response.text
    token = participant_response.json()["start_url"].split("token=", 1)[1]
    launch_response = client.post("/v1/assessment-launch", json={"token": token})
    assert launch_response.status_code == 201, launch_response.text
    session_id = UUID(launch_response.json()["session_id"])
    session = session_repository.get_session(session_id)
    assert session is not None
    save_session_in_status(
        session.model_copy(
            update={
                "status": "scored",
                "policy": {
                    **{
                        key: value
                        for key, value in session.policy.items()
                        if key != "feedback_condition"
                    },
                    "role_context": {
                        "unit": "Bowers CIS",
                        "role": "Research administration specialist",
                    },
                },
            }
        )
    )
    score = steps_score(session_id)
    persist_scored_result(
        session_id,
        score,
        report=Report(
            session_id=session_id,
            score_result=score,
            interpretation=Interpretation(summary="Test-only export report."),
        ),
    )
    return run, str(session_id)


def _create_empty_run(client, admin_headers) -> dict:
    seeded = create_frozen_session()
    response = client.post(
        "/v1/assessment-runs",
        headers=admin_headers,
        json={
            "title": "R-5 empty export test run",
            "task_family_id": str(seeded.task_family_id),
            "policy": {
                "condition_assignment": "fixed",
                "feedback_condition": "ai_feedback",
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_participant_export_uses_cohort_display_scores_and_has_no_pii_columns(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run, session_id = _create_scored_run(client, admin_headers, monkeypatch)

    response = client.get(
        f"/v1/assessment-runs/{run['id']}/export.csv",
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    reader = csv.DictReader(io.StringIO(response.text))
    assert reader.fieldnames == PARTICIPANT_EXPORT_CSV_HEADER
    assert PROHIBITED_EXPORT_FIELDS.isdisjoint(reader.fieldnames)
    row = next(reader)
    assert row["session_id"] == session_id
    assert row["function"] == "Bowers CIS"
    assert row["feedback_condition"] == ""
    assert row["delegation_score"] == "4"
    assert row["deliver_score"] == ""
    assert row["description_score"] == "3"
    assert (row["scoring_protocol"], row["task1_delegation_level"], row["task1_diligence_level"]) == ("steps_v1", "4", "5")
    # A one-task run cannot earn an improvement bonus; its overall cells stay empty.
    assert row["task1_overall_5dim"] == row["task1_overall_shown"] == ""
    assert row["task2_overall_5dim"] == ""
    assert row["bonus_status"] == "not_applicable"
    assert row["score_status"] == ""


LOW = {"description": 3, "delegation": 3, "discernment": 3, "diligence": 3}
HIGH = {**LOW, "diligence": 4}
TOP = dict.fromkeys(LOW, 5)


@pytest.mark.parametrize('improvement_bonus', [False, True])
def test_one_task_bonus_export_changes_only_status(client, admin_headers, monkeypatch, improvement_bonus):
    run, _ = _create_scored_run(client, admin_headers, monkeypatch)
    path = f"/v1/assessment-runs/{run['id']}"
    assert client.patch(path, headers=admin_headers, json={
        'policy': {'improvement_bonus': False}}).status_code == 200
    before = client.get(path + '/export.csv', headers=admin_headers)
    assert before.status_code == 200, before.text
    assert client.patch(path, headers=admin_headers, json={
        'policy': {'improvement_bonus': improvement_bonus}}).status_code == 200
    after = client.get(path + '/export.csv', headers=admin_headers)
    assert after.status_code == 200, after.text
    reader = csv.DictReader(io.StringIO(after.text))
    assert reader.fieldnames == PARTICIPANT_EXPORT_CSV_HEADER
    row = next(reader)
    expected = next(csv.DictReader(io.StringIO(before.text)))
    expected['bonus_status'] = 'not_applicable' if improvement_bonus else ''
    assert row == expected


@pytest.mark.parametrize(
    "task1,task2,expected",
    [
        (LOW, HIGH, "improved"),
        (LOW, LOW, "not_improved"),
        (HIGH, LOW, "not_improved"),
        (TOP, TOP, "improved"),
        (None, None, "pending_task1"),
        (LOW, None, "pending_task2"),
    ],
)
def test_bonus_export_compares_steps_v1_levels_on_both_rows(
    client, admin_headers, task1, task2, expected,
) -> None:
    family = create_two_attempt_candidate_workspace_family()
    run = client.post("/v1/assessment-runs", headers=admin_headers, json={
        "title": "Bonus export", "task_family_id": str(family.id),
        "policy": {"condition_assignment": "fixed", "feedback_condition": "self_reflection", "improvement_bonus": True},
    })
    assert run.status_code == 201, run.text
    run_id = run.json()["id"]
    participant = client.post(f"/v1/assessment-runs/{run_id}/participants", headers=admin_headers, json={
        "participant_label": "Bonus candidate", "participant_email": "bonus@example.test",
    })
    launched = client.post("/v1/assessment-launch", json={"token": participant.json()["start_url"].split("token=", 1)[1]})
    assert launched.status_code == 201, launched.text
    first_id = UUID(launched.json()["session_id"])
    headers = {"Authorization": f"Bearer {launched.json()['access_token']}"}
    acknowledged = client.post(f"/v1/sessions/{first_id}/events", headers=headers, json={"events": [
        {"event_type": "candidate_preflight_acknowledged", "payload": {}},
        {"event_type": "preflight_completed", "payload": {"source": "cowork_preflight"}},
    ]})
    assert acknowledged.status_code == 202, acknowledged.text
    session = session_repository.get_session(first_id)
    session_repository.save_session(session.model_copy(update={"status": "submitted"}))

    def score_task(session_id, levels):
        if levels is None:
            return
        score = steps_score(session_id, levels=levels)
        persist_scored_result(session_id, score, report=Report(
            session_id=session_id, score_result=score, interpretation=Interpretation(summary="Export fixture."),
        ))

    score_task(first_id, task1)
    submit_self_assessment(client, first_id, headers)
    reflection = client.post(f"/v1/assessment-sessions/{first_id}/self-reflection", headers=headers, json={
        "did_well": "x" * 100, "improve_next": "y" * 100,
    })
    assert reflection.status_code == 201, reflection.text
    if task2 is not None:
        reaction = client.post(f"/v1/assessment-sessions/{first_id}/feedback-reaction", headers=headers,
                               json={"usefulness": "very"})
        assert reaction.status_code == 201, reaction.text
        second = client.post("/v1/assessment-launch", json={"token": reflection.json()["next_attempt_start_url"].split("token=", 1)[1]})
        assert second.status_code == 201, second.text
        score_task(UUID(second.json()["session_id"]), task2)
    exported = client.get(f"/v1/assessment-runs/{run_id}/export.csv", headers=admin_headers)
    assert exported.status_code == 200, exported.text
    rows = list(csv.DictReader(io.StringIO(exported.text)))
    assert len(rows) == 2
    for row in rows:
        assert row["bonus_status"] == expected
        assert row["task1_overall_5dim"] == row["task2_overall_5dim"] == ""
        for index, levels in ((1, task1), (2, task2)):
            for key in LOW:
                assert row[f"task{index}_{key}_level"] == (str(levels[key]) if levels else "")


def test_participant_export_rejects_scored_row_missing_required_dimension(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run, session_id = _create_scored_run(client, admin_headers, monkeypatch)
    rows = cohort_report.load_cohort_participant_rows("tenant_a")
    malformed = replace(
        rows[0],
        dimension_scores={
            key: value
            for key, value in rows[0].dimension_scores.items()
            if key != "description"
        },
    )
    monkeypatch.setattr(
        cohort_report,
        "load_cohort_participant_rows",
        lambda _tenant_id: [malformed],
    )

    response = client.get(
        f"/v1/assessment-runs/{run['id']}/export.csv",
        headers=admin_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Participant export data is inconsistent. Retry scoring for "
        "affected sessions or contact support."
    )
    assert session_id not in response.text


def test_participant_export_ignores_invalid_score_outside_the_run(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run, _ = _create_scored_run(client, admin_headers, monkeypatch)
    unrelated_session = create_frozen_session(
        candidate_id="unrelated-invalid-cohort-score",
        status="scored",
    )
    saved = persist_scored_result(unrelated_session.id, steps_score(unrelated_session.id))
    # No score writer builds an out-of-range dimension; a stored row can still hold one.
    with SessionLocal() as db:
        db.get(ScoreResultModel, str(saved.id)).dimension_scores = {"delegation": 1.1}
        db.commit()
    with pytest.raises(
        cohort_report.CohortReportStateError,
        match="invalid dimension score",
    ):
        cohort_report.build_cohort_report("tenant_a")

    response = client.get(
        f"/v1/assessment-runs/{run['id']}/export.csv",
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text


def test_event_export_emits_only_telemetry_envelope_rows(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run, session_id = _create_scored_run(client, admin_headers, monkeypatch)
    session_repository.append_events(
        UUID(session_id),
        [
            {
                "event_type": "assistant_message",
                "payload": {
                    "message": "must-not-export@example.test",
                    "reply": "Raw model content must not export.",
                },
            },
        ],
        producer="assistant",
    )
    session_repository.append_events(
        UUID(session_id),
        [
            {
                "event_type": "sql_query_run",
                "payload": {"query": "select private_candidate_data"},
            }
        ],
        producer="execution_runtime",
    )

    response = client.get(
        f"/v1/assessment-runs/{run['id']}/events.csv",
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    reader = csv.DictReader(io.StringIO(response.text))
    assert reader.fieldnames == EVENT_EXPORT_CSV_HEADER
    assert PROHIBITED_EXPORT_FIELDS.isdisjoint(reader.fieldnames)
    rows = list(reader)
    exported_types = {row["event_type"] for row in rows}
    assert {"assistant_message", "sql_query_run"}.issubset(exported_types)
    assert all(row["run_id"] == run["id"] for row in rows)
    assert all(row["session_id"] == session_id for row in rows)
    assert "must-not-export@example.test" not in response.text
    assert "Raw model content must not export." not in response.text
    assert "private_candidate_data" not in response.text


def test_empty_run_exports_are_header_only(client, admin_headers) -> None:
    run = _create_empty_run(client, admin_headers)

    participant_response = client.get(
        f"/v1/assessment-runs/{run['id']}/export.csv",
        headers=admin_headers,
    )
    event_response = client.get(
        f"/v1/assessment-runs/{run['id']}/events.csv",
        headers=admin_headers,
    )

    assert participant_response.status_code == 200, participant_response.text
    participant_reader = csv.DictReader(io.StringIO(participant_response.text))
    assert list(participant_reader) == []
    assert participant_reader.fieldnames is not None
    assert {"function", *DIMENSION_EXPORT_COLUMNS}.issubset(
        participant_reader.fieldnames
    )
    assert event_response.status_code == 200, event_response.text
    event_reader = csv.DictReader(io.StringIO(event_response.text))
    assert event_reader.fieldnames == EVENT_EXPORT_CSV_HEADER
    assert list(event_reader) == []


def test_participant_export_returns_sanitized_unavailable_response(
    client,
    admin_headers,
    monkeypatch,
) -> None:
    run = _create_empty_run(client, admin_headers)

    def unavailable(_tenant_id: str):
        raise TenantRoutingError("sensitive database route detail")

    monkeypatch.setattr(cohort_report, "get_session_for_tenant", unavailable)

    response = client.get(
        f"/v1/assessment-runs/{run['id']}/export.csv",
        headers=admin_headers,
    )

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Participant export is temporarily unavailable. Retry the request or "
        "contact support."
    )
    assert "sensitive database route detail" not in response.text
