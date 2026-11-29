from __future__ import annotations

import random
from dataclasses import fields, replace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.core.security import UserContext
from app.db.router import clear_engine_cache, get_engine_for_tenant
from app.db.session import SessionLocal
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
)
from app.models.entities import (
    ScoreResultModel,
)
from app.models.sessions import (
    SessionModel,
)
from app.schemas.contracts import (
    CohortFunnel,
    CohortGroupBreakdown,
    CohortReportResponse,
)
from app.schemas.contracts import CohortScoreSpread
from app.services import cohort_report
from app.services.cohort_report import (
    REPORTING_FLOOR,
    CohortParticipantRow,
    aggregate_cohort_groups,
    assemble_cohort_report,
    build_cohort_report,
)
from app.services.tenant_migration import migrate_tenant_to_isolated
from helpers import STEPS_LEVELS, create_frozen_session, ensure_task_family, persist_scored_result, steps_score


def _seed_invitation(
    *,
    tenant_id: str = "tenant_a",
    task_family_id: str | None = None,
    session_id: str | None = None,
    participant_id: str | None = None,
    attempt_group_id: str | None = None,
    attempt_index: int | None = None,
    attempt_role: str = "single",
    is_preview: bool = False,
    run_id: str | None = None,
) -> str:
    invitation_id = participant_id or str(uuid4())
    family_id = task_family_id or ensure_task_family(uuid4(), tenant_id=tenant_id)
    token_hash = uuid4().hex + uuid4().hex
    with SessionLocal() as db:
        db.add(
            AssessmentParticipantModel(
                id=invitation_id,
                organization_id=tenant_id,
                run_id=run_id,
                task_family_id=family_id,
                is_preview=is_preview,
                session_id=session_id,
                participant_label="Synthetic cohort participant",
                participant_email=f"synthetic-{invitation_id}@example.test",
                launch_token_hash=token_hash,
                launch_metadata={},
                attempt_group_id=attempt_group_id,
                attempt_index=attempt_index,
                attempt_role=attempt_role,
            )
        )
        db.commit()
    return invitation_id


def _seed_cohort_session(
    *,
    status: str,
    unit: str | None = None,
    role: str | None = None,
    levels: dict[str, int] | None = None,
    attempt_index: int = 1,
    attempt_group_id: str | None = None,
    attempt_role: str = "single",
    seed_invitation: bool = True,
    run_id: str | None = None,
) -> str:
    participant_id = str(uuid4())
    group_id = attempt_group_id or participant_id
    role_context = {
        key: value
        for key, value in {"unit": unit, "role": role}.items()
        if value is not None
    }
    session = create_frozen_session(
        candidate_id=f"candidate-{participant_id}",
        status=status,
        policy={
            "assessment_mode": "assessment",
            "assessment_participant_id": participant_id,
            "attempt_group_id": group_id,
            "attempt_index": attempt_index,
            "attempt_role": attempt_role,
            "role_context": role_context,
        },
    )
    if levels is not None:
        persist_scored_result(session.id, steps_score(session.id, levels={**STEPS_LEVELS, **levels}))
    if seed_invitation:
        _seed_invitation(
            task_family_id=str(session.task_family_id),
            session_id=str(session.id),
            participant_id=participant_id,
            attempt_group_id=group_id,
            attempt_index=attempt_index,
            attempt_role=attempt_role,
            run_id=run_id,
        )
    return str(session.id)


def _seed_run(*, tenant_id: str = "tenant_a") -> str:
    run_id = str(uuid4())
    with SessionLocal() as db:
        db.add(
            AssessmentRunModel(
                id=run_id,
                organization_id=tenant_id,
                task_family_id=ensure_task_family(uuid4(), tenant_id=tenant_id),
                attempt_keys=["attempt_1"],
                policy={},
                title="Synthetic cohort run",
                status="active",
            )
        )
        db.commit()
    return run_id


def test_cohort_report_dto_serializes_whole_scores_and_honest_suppression() -> None:
    response = CohortReportResponse(
        funnel=CohortFunnel(invited=6, started=5, submitted=4, scored=3),
        retired_score_excluded_count=0,
        by_unit=[
            CohortGroupBreakdown(
                key="Operations",
                suppressed=False,
                scored_participant_count=5,
                dimension_averages={"delegation": 4, "deliver": 3},
                dimension_distributions={
                    "delegation": {
                        "score_0": 0,
                        "score_1": 0,
                        "score_2": 0,
                        "score_3": 1,
                        "score_4": 3,
                        "score_5": 1,
                    },
                    "deliver": {
                        "score_0": 0,
                        "score_1": 0,
                        "score_2": 1,
                        "score_3": 3,
                        "score_4": 1,
                        "score_5": 0,
                    },
                },
                dimension_spreads={
                    "delegation": {"min": 3, "max": 5},
                    "deliver": {"min": 2, "max": 4},
                },
                dimension_scored_counts={"delegation": 5, "deliver": 5},
                deliverable_quality_bands={
                    "strong": 1,
                    "developing": 3,
                    "focus": 0,
                    "not_yet_observed": 1,
                },
            ),
            CohortGroupBreakdown(key="Finance", suppressed=True),
        ],
        by_role=[],
    )

    payload = response.model_dump(mode="json")

    assert payload["by_unit"][0]["dimension_averages"] == {
        "delegation": 4,
        "deliver": 3,
    }
    assert all(
        isinstance(score, int)
        for score in payload["by_unit"][0]["dimension_averages"].values()
    )
    assert payload["by_unit"][0]["dimension_distributions"]["delegation"] == {
        "score_0": 0,
        "score_1": 0,
        "score_2": 0,
        "score_3": 1,
        "score_4": 3,
        "score_5": 1,
    }
    assert payload["by_unit"][0]["dimension_spreads"]["deliver"] == {
        "min": 2,
        "max": 4,
    }
    assert payload["by_unit"][0]["dimension_scored_counts"] == {
        "delegation": 5,
        "deliver": 5,
    }
    assert payload["by_unit"][1] == {
        "key": "Finance",
        "suppressed": True,
    }


def test_suppressed_cohort_group_schema_rejects_every_new_statistic() -> None:
    new_statistics = {
        "dimension_distributions": {
            "delegation": {
                "score_0": 0,
                "score_1": 0,
                "score_2": 0,
                "score_3": 0,
                "score_4": 4,
                "score_5": 0,
            }
        },
        "dimension_spreads": {"delegation": {"min": 4, "max": 4}},
        "dimension_scored_counts": {"delegation": 4},
        "deliverable_quality_bands": {
            "strong": 4,
            "developing": 0,
            "focus": 0,
            "not_yet_observed": 0,
        },
    }

    for field_name, value in new_statistics.items():
        with pytest.raises(
            ValidationError,
            match="suppressed cohort groups cannot expose statistics",
        ):
            CohortGroupBreakdown(
                key="Below floor",
                suppressed=True,
                **{field_name: value},
            )


def test_cohort_report_dto_never_serializes_adaptive_feedback_pair() -> None:
    response = CohortReportResponse(
        funnel=CohortFunnel(),
        retired_score_excluded_count=0,
        by_unit=[],
        by_role=[],
    )

    assert "adaptive_feedback_pair" not in response.model_dump_json()
    assert "adaptive_feedback_pair" not in str(CohortReportResponse.model_json_schema())


def test_cohort_score_spread_accepts_an_all_zero_range() -> None:
    assert CohortScoreSpread(min=0, max=0).model_dump() == {"min": 0, "max": 0}


def test_single_participant_group_builds_display_statistics() -> None:
    rows = [
        CohortParticipantRow(
            session_id="session-1",
            participant_id="participant-1",
            attempt_group_id="participant-1",
            attempt_index=1,
            attempt_role="single",
            status="scored",
            unit="Operations",
            role="Analyst",
            dimension_scores={"delegation": 0.7, "deliver": 0.9},
        )
    ]

    aggregate = aggregate_cohort_groups(rows, group_field="unit")[0]

    assert aggregate.key == "Operations"
    assert aggregate.scored_participant_count == 1
    assert aggregate.dimension_distributions == {
        "delegation": {0: 0, 1: 0, 2: 0, 3: 0, 4: 1, 5: 0},
        "deliver": {0: 0, 1: 0, 2: 0, 3: 0, 4: 0, 5: 1},
    }
    assert aggregate.dimension_spreads == {
        "delegation": (4, 4),
        "deliver": (5, 5),
    }
    assert aggregate.dimension_scored_counts == {
        "delegation": 1,
        "deliver": 1,
    }


def test_mixed_attempt_group_counts_one_person_and_uses_final_attempt_scores() -> None:
    rows = [
        CohortParticipantRow(
            session_id="session-a1",
            participant_id="participant-a1",
            attempt_group_id="candidate-a",
            attempt_index=1,
            attempt_role="baseline_evidence",
            status="scored",
            unit="Operations",
            role="Analyst",
            dimension_scores={"delegation": 0.2},
        ),
        CohortParticipantRow(
            session_id="session-a2",
            participant_id="participant-a2",
            attempt_group_id="candidate-a",
            attempt_index=2,
            attempt_role="final_memo",
            status="scored",
            unit="Operations",
            role="Analyst",
            dimension_scores={"delegation": 0.8, "deliver": 0.6},
        ),
    ]

    aggregate = aggregate_cohort_groups(rows, group_field="unit")[0]

    assert aggregate.scored_participant_count == 1
    assert aggregate.dimension_distributions == {
        "delegation": {0: 0, 1: 0, 2: 0, 3: 0, 4: 1, 5: 0},
        "deliver": {0: 0, 1: 0, 2: 0, 3: 1, 4: 0, 5: 0},
    }
    assert aggregate.dimension_spreads == {
        "delegation": (4, 4),
        "deliver": (3, 3),
    }
    assert aggregate.dimension_scored_counts == {
        "delegation": 1,
        "deliver": 1,
    }


def test_final_scored_attempt_does_not_score_person_while_earlier_attempt_pending() -> None:
    rows = [
        CohortParticipantRow(
            session_id="session-a1",
            participant_id="participant-a1",
            attempt_group_id="candidate-a",
            attempt_index=1,
            attempt_role="baseline_evidence",
            status="submitted",
            unit="Operations",
            role="Analyst",
            dimension_scores={},
        ),
        CohortParticipantRow(
            session_id="session-a2",
            participant_id="participant-a2",
            attempt_group_id="candidate-a",
            attempt_index=2,
            attempt_role="final_memo",
            status="scored",
            unit="Operations",
            role="Analyst",
            dimension_scores={"delegation": 0.8},
        ),
    ]

    aggregate = aggregate_cohort_groups(rows, group_field="unit")[0]

    assert aggregate.scored_participant_count == 0
    assert aggregate.dimension_distributions == {}
    assert aggregate.dimension_spreads == {}
    assert aggregate.dimension_scored_counts == {}


def test_scored_baseline_without_final_attempt_is_incomplete(client) -> None:
    _seed_cohort_session(
        status="scored",
        unit="Operations",
        role="Analyst",
        levels={},
        attempt_group_id=str(uuid4()),
        attempt_index=1,
        attempt_role="baseline_evidence",
    )

    read_model = build_cohort_report("tenant_a")
    aggregate = aggregate_cohort_groups(
        list(read_model.participant_rows),
        group_field="unit",
    )[0]

    assert read_model.response.funnel == CohortFunnel(
        invited=1,
        started=1,
        submitted=0,
        scored=0,
    )
    funnel = read_model.response.funnel
    assert funnel.invited >= funnel.started >= funnel.submitted >= funnel.scored
    assert aggregate.scored_participant_count == 0
    assert aggregate.dimension_distributions == {}
    assert aggregate.dimension_spreads == {}
    assert aggregate.dimension_scored_counts == {}
    assert read_model.participant_rows[0].attempt_role == "baseline_evidence"


def test_adaptive_feedback_pair_is_not_an_aggregation_input() -> None:
    assert "adaptive_feedback_pair" not in {
        field.name for field in fields(CohortParticipantRow)
    }


def test_read_model_maps_session_lifecycle_and_exposes_export_rows(client) -> None:
    _seed_cohort_session(status="created", unit="Operations", role="Analyst")
    _seed_cohort_session(status="active")
    _seed_cohort_session(status="submitted")
    scored_session_id = _seed_cohort_session(
        status="scored",
        levels={},
    )

    read_model = build_cohort_report("tenant_a")

    assert read_model.response.funnel == CohortFunnel(
        invited=4,
        started=3,
        submitted=2,
        scored=1,
    )
    assert any(
        group.key == "unspecified" and group.suppressed
        for group in read_model.response.by_unit
    )
    assert any(
        group.key == "unspecified" and group.suppressed
        for group in read_model.response.by_role
    )
    scored_row = next(
        row for row in read_model.participant_rows
        if row.session_id == scored_session_id
    )
    assert scored_row.unit == "unspecified"
    assert scored_row.role == "unspecified"
    assert scored_row.dimension_scores == {"description": 0.6, "delegation": 0.8, "discernment": 0.4, "diligence": 1.0}
    assert "adaptive_feedback_pair" not in {
        field.name for field in fields(scored_row)
    }


def test_invited_counts_participant_without_session_and_leaves_other_stages_empty(
    client,
) -> None:
    _seed_invitation()

    response = build_cohort_report("tenant_a").response

    assert response.funnel == CohortFunnel(
        invited=1,
        started=0,
        submitted=0,
        scored=0,
    )
    assert response.by_unit == []
    assert response.by_role == []


def test_multiple_attempt_sessions_do_not_change_participant_based_invited_count(
    client,
) -> None:
    started_group = str(uuid4())
    _seed_cohort_session(
        status="created",
        attempt_group_id=started_group,
        attempt_index=1,
        attempt_role="baseline_evidence",
    )
    _seed_cohort_session(
        status="active",
        attempt_group_id=started_group,
        attempt_index=2,
        attempt_role="final_memo",
    )

    submitted_group = str(uuid4())
    _seed_cohort_session(
        status="submitted",
        attempt_group_id=submitted_group,
        attempt_index=1,
        attempt_role="baseline_evidence",
    )
    _seed_cohort_session(
        status="scored",
        levels={},
        attempt_group_id=submitted_group,
        attempt_index=2,
        attempt_role="final_memo",
    )

    scored_group = str(uuid4())
    for attempt_index in (1, 2):
        _seed_cohort_session(
            status="scored",
            levels={},
            attempt_group_id=scored_group,
            attempt_index=attempt_index,
            attempt_role=(
                "baseline_evidence" if attempt_index == 1 else "final_memo"
            ),
        )

    read_model = build_cohort_report("tenant_a")

    assert read_model.response.funnel == CohortFunnel(
        invited=3,
        started=3,
        submitted=2,
        scored=1,
    )
    assert len(read_model.participant_rows) == 6


def test_funnel_does_not_clamp_started_to_literal_invited_count(client) -> None:
    _seed_cohort_session(status="active", seed_invitation=False)

    funnel = build_cohort_report("tenant_a").response.funnel

    assert funnel == CohortFunnel(
        invited=0,
        started=1,
        submitted=0,
        scored=0,
    )


def test_reporting_floor_suppresses_four_and_reports_five_with_whole_scores(
    client,
) -> None:
    for _ in range(4):
        _seed_cohort_session(
            status="scored",
            unit="Small group",
            role="Small role",
            levels={},
        )
    for level in (3, 3, 4, 4, 5):
        _seed_cohort_session(
            status="scored",
            unit="Exact floor",
            role="Exact role",
            levels={"delegation": level},
        )

    response = build_cohort_report("tenant_a").response
    by_unit = {group.key: group for group in response.by_unit}

    assert by_unit["Small group"].model_dump(mode="json") == {
        "key": "Small group",
        "suppressed": True,
    }
    assert by_unit["Exact floor"].suppressed is False
    assert by_unit["Exact floor"].scored_participant_count == 5
    assert by_unit["Exact floor"].dimension_averages == {
        "delegation": 4,
        "description": 3,
        "discernment": 2,
        "diligence": 5,
    }
    exact_floor = by_unit["Exact floor"].model_dump(mode="json")
    assert exact_floor["dimension_distributions"]["delegation"] == {
        "score_0": 0,
        "score_1": 0,
        "score_2": 0,
        "score_3": 2,
        "score_4": 2,
        "score_5": 1,
    }
    assert exact_floor["dimension_distributions"]["description"] == {
        "score_0": 0,
        "score_1": 0,
        "score_2": 0,
        "score_3": 5,
        "score_4": 0,
        "score_5": 0,
    }
    assert exact_floor["dimension_spreads"] == {
        "delegation": {"min": 3, "max": 5},
        "description": {"min": 3, "max": 3},
        "discernment": {"min": 2, "max": 2},
        "diligence": {"min": 5, "max": 5},
    }
    assert exact_floor["dimension_scored_counts"] == dict.fromkeys(STEPS_LEVELS, 5)


def test_display_rounding_is_shared_by_average_distribution_and_spread() -> None:
    # Steps scores are whole display steps; in-memory rows reach the values between them.
    rows = [
        _synthetic_person(index, unit="Rounding group", role="Rounding role", run_id=None,
                          dimensions=("delegation",), score=score)
        for index, score in enumerate((0.29, 0.30, 0.49, 0.50, 0.90))
    ]
    group = assemble_cohort_report(rows, run_ids=[], run_id=None, invited=5).response.by_unit[0]

    assert group.dimension_averages == {"delegation": 3}
    payload = group.model_dump(mode="json")
    assert payload["dimension_distributions"] == {
        "delegation": {
            "score_0": 0,
            "score_1": 1,
            "score_2": 2,
            "score_3": 1,
            "score_4": 0,
            "score_5": 1,
        }
    }
    assert payload["dimension_spreads"] == {"delegation": {"min": 1, "max": 5}}
    assert payload["dimension_scored_counts"] == {"delegation": 5}


@pytest.mark.parametrize("value", [-0.3, 1.1])
def test_display_score_rejects_results_outside_zero_to_five(value: float) -> None:
    with pytest.raises(
        cohort_report.CohortReportStateError,
        match="outside the display scale",
    ):
        cohort_report.display_dimension_score(value)


def test_unspecified_group_reports_distribution_spread_and_dimension_count(client) -> None:
    for level in (1, 2, 3, 4, 5):
        _seed_cohort_session(
            status="scored",
            levels={"delegation": level},
        )

    group = next(
        item
        for item in build_cohort_report("tenant_a").response.by_unit
        if item.key == "unspecified"
    )

    assert group.suppressed is False
    assert group.dimension_averages == {"delegation": 3, "description": 3, "discernment": 2, "diligence": 5}
    payload = group.model_dump(mode="json")
    assert payload["dimension_distributions"]["delegation"] == {
        "score_0": 0,
        "score_1": 1,
        "score_2": 1,
        "score_3": 1,
        "score_4": 1,
        "score_5": 1,
    }
    assert payload["dimension_spreads"]["delegation"] == {"min": 1, "max": 5}
    assert payload["dimension_scored_counts"] == dict.fromkeys(STEPS_LEVELS, 5)


def test_reporting_floor_cannot_be_bypassed_with_multiple_attempts_per_person(
    client,
) -> None:
    for _ in range(3):
        attempt_group_id = str(uuid4())
        for attempt_index in (1, 2):
            _seed_cohort_session(
                status="scored",
                unit="Three people",
                role="Analyst",
                levels={},
                attempt_group_id=attempt_group_id,
                attempt_index=attempt_index,
                attempt_role=(
                    "baseline_evidence" if attempt_index == 1 else "final_memo"
                ),
            )

    response = build_cohort_report("tenant_a").response
    by_unit = {group.key: group for group in response.by_unit}

    assert by_unit["Three people"].model_dump(mode="json") == {
        "key": "Three people",
        "suppressed": True,
    }


def test_run_scope_limits_funnel_and_groups_to_that_run(client) -> None:
    run_a = _seed_run()
    run_b = _seed_run()
    for _ in range(5):
        _seed_cohort_session(
            status="scored",
            unit="Operations",
            levels={},
            run_id=run_a,
        )
    _seed_cohort_session(status="active", unit="Finance", run_id=run_b)
    _seed_invitation(run_id=run_b)
    _seed_cohort_session(status="submitted", unit="Unassigned")

    run_a_report = build_cohort_report("tenant_a", run_id=run_a).response
    run_b_report = build_cohort_report("tenant_a", run_id=run_b).response
    tenant_report = build_cohort_report("tenant_a").response

    assert run_a_report.funnel == CohortFunnel(invited=5, started=5, submitted=5, scored=5)
    assert [group.key for group in run_a_report.by_unit] == ["Operations"]
    assert run_a_report.by_unit[0].scored_participant_count == 5
    assert run_b_report.funnel == CohortFunnel(invited=2, started=1, submitted=0, scored=0)
    assert [(group.key, group.suppressed) for group in run_b_report.by_unit] == [("Finance", True)]
    assert tenant_report.funnel == CohortFunnel(invited=8, started=7, submitted=6, scored=5)
    assert {group.key for group in tenant_report.by_unit} == {"Operations", "Finance", "Unassigned"}


def test_cohort_report_run_filter_returns_404_for_unknown_and_foreign_runs(
    client,
    hiring_specialist_headers,
) -> None:
    own_run = _seed_run()
    foreign_run = _seed_run(tenant_id="tenant_b")
    _seed_cohort_session(status="active", unit="Operations", run_id=own_run)

    own = client.get(
        f"/v1/analytics/cohort-report?run_id={own_run}",
        headers=hiring_specialist_headers,
    )
    assert own.status_code == 200, own.text
    assert own.json()["funnel"]["started"] == 1
    for run_id in (foreign_run, str(uuid4())):
        response = client.get(
            f"/v1/analytics/cohort-report?run_id={run_id}",
            headers=hiring_specialist_headers,
        )
        assert response.status_code == 404
        assert response.json()["detail"] == "assessment run not found"


def test_deliverable_quality_bands_count_each_scored_person_once(client) -> None:
    for _ in range(4):
        _seed_cohort_session(status="scored", unit="Operations", levels={})
    # Two attempts, one person: only the final attempt counts.
    group_id = str(uuid4())
    for attempt_index in (1, 2):
        _seed_cohort_session(
            status="scored",
            unit="Operations",
            levels={},
            attempt_index=attempt_index,
            attempt_group_id=group_id,
        )
    _seed_cohort_session(status="scored", unit="Finance", levels={})

    response = build_cohort_report("tenant_a").response
    by_unit = {group.key: group for group in response.by_unit}

    # The AI Fluency Scorer has no Deliverable Quality band.
    assert by_unit["Operations"].model_dump(mode="json")["deliverable_quality_bands"] == {
        "strong": 0,
        "developing": 0,
        "focus": 0,
        "not_yet_observed": 5,
    }
    assert by_unit["Finance"].model_dump(mode="json") == {"key": "Finance", "suppressed": True}
    # Total minus Operations would reveal the one Finance person's band.
    assert "deliverable_quality_bands" not in response.model_dump(mode="json")


@pytest.mark.parametrize(
    ("people", "total_shown"),
    [
        # Units: one person outside the disclosed units would be total minus Operations.
        ([("Operations", "Analyst", 5), ("Finance", "Analyst", 1)], False),
        ([("Operations", "Analyst", 5), ("Finance", "Analyst", 4)], False),
        ([("Operations", "Analyst", 5), ("Finance", "Analyst", 5)], True),
        ([("Operations", "Analyst", 5), ("Finance", "Analyst", 3), ("Legal", "Analyst", 2)], True),
        # Roles: the same rule holds for the role grouping on its own.
        ([("Operations", "Analyst", 3), ("Finance", "Analyst", 2), ("Legal", "Manager", 1)], False),
        ([("Operations", "Analyst", 5), ("Operations", "Manager", 3), ("Operations", "Lead", 2)], True),
    ],
)
def test_all_units_band_counts_hide_when_a_suppressed_complement_could_be_subtracted(
    client,
    people: list[tuple[str, str, int]],
    total_shown: bool,
) -> None:
    run_id = _seed_run()
    for unit, role, count in people:
        for _ in range(count):
            _seed_cohort_session(
                status="scored",
                unit=unit,
                role=role,
                levels={},
                run_id=run_id,
            )
    # Another run's people never enter this run's complement.
    _seed_cohort_session(
        status="scored",
        unit="Operations",
        role="Analyst",
        levels={},
        run_id=_seed_run(),
    )

    payload = build_cohort_report("tenant_a", run_id=run_id).response.model_dump(mode="json")

    scored = sum(count for _, _, count in people)
    assert payload["funnel"]["scored"] == scored
    if total_shown:
        assert payload["deliverable_quality_bands"] == {
            "strong": 0,
            "developing": 0,
            "focus": 0,
            "not_yet_observed": scored,
        }
    else:
        assert "deliverable_quality_bands" not in payload


def test_a_role_minus_the_disclosed_units_cannot_expose_a_suppressed_unit(client) -> None:
    for unit, count in (("Operations", 5), ("Finance", 5), ("Legal", 2)):
        for _ in range(count):
            _seed_cohort_session(
                status="scored",
                unit=unit,
                role="Analyst",
                levels={},
            )

    response = build_cohort_report("tenant_a").response

    # Analyst minus Operations minus Finance would be the two Legal people.
    assert {group.key: group.suppressed for group in response.by_unit} == {
        "Finance": False,
        "Legal": True,
        "Operations": False,
    }
    assert {group.key: group.suppressed for group in response.by_role} == {"Analyst": True}
    assert response.deliverable_quality_bands is None


def test_people_outside_a_run_have_a_published_count_but_no_published_value(
    client,
) -> None:
    run_a = _seed_run()
    run_b = _seed_run()
    for run_id, count in ((run_a, 5), (run_b, 2)):
        for _ in range(count):
            _seed_cohort_session(
                status="scored",
                unit="Operations",
                role="Analyst",
                levels={},
                run_id=run_id,
            )

    run_a_report = build_cohort_report("tenant_a", run_id=run_a).response
    run_b_report = build_cohort_report("tenant_a", run_id=run_b).response
    tenant_report = build_cohort_report("tenant_a").response

    # Population sizes are not protected: the funnels give run B's two people.
    assert tenant_report.funnel.scored - run_a_report.funnel.scored == 2
    # No scope publishes a score or band that counts them.
    for report in (run_b_report, tenant_report):
        assert all(group.suppressed for group in (*report.by_unit, *report.by_role))
        assert report.deliverable_quality_bands is None
    # Run A publishes only its own five people.
    assert run_a_report.by_unit[0].scored_participant_count == 5 == run_a_report.funnel.scored
    assert run_a_report.deliverable_quality_bands is not None


def _synthetic_person(
    index: int,
    *,
    unit: str,
    role: str,
    run_id: str | None,
    scored: bool = True,
    dimensions: tuple[str, ...] = ("delegation", "deliver"),
    band: str = "developing",
    score: float = 0.6,
) -> CohortParticipantRow:
    return CohortParticipantRow(
        session_id=f"person-{index}",
        participant_id=None,
        attempt_group_id=None,
        attempt_index=None,
        attempt_role="single",
        status="scored" if scored else "submitted",
        unit=unit,
        role=role,
        dimension_scores={dimension: score for dimension in dimensions} if scored else {},
        deliverable_quality_band=band if scored else "not_yet_observed",
        run_id=run_id,
    )


def _probe_population(
    groups: list[tuple[str, str, str | None, int]],
) -> list[CohortParticipantRow]:
    rows: list[CohortParticipantRow] = []
    for unit, role, run_id, count in groups:
        rows.extend(
            _synthetic_person(len(rows), unit=unit, role=role, run_id=run_id)
            for _ in range(count)
        )
    return rows


def _random_population(seed: int) -> list[CohortParticipantRow]:
    rng = random.Random(seed)
    rows: list[CohortParticipantRow] = []
    for index in range(rng.randint(18, 40)):
        rows.append(
            _synthetic_person(
                index,
                unit=rng.choices(("Operations", "Finance", "Legal"), weights=(6, 3, 1))[0],
                role=rng.choices(("Analyst", "Manager"), weights=(4, 1))[0],
                run_id=rng.choices(("run-1", "run-2", None), weights=(6, 3, 1))[0],
                scored=rng.random() < 0.9,
                # Legacy scores omit unobserved dimensions.
                dimensions=("delegation", "deliver", "adaptive_flexibility")
                if rng.random() < 0.15
                else ("delegation", "deliver"),
                band=rng.choice(("strong", "developing", "focus", "not_yet_observed")),
                score=rng.random(),
            )
        )
    return rows


_PROPERTY_POPULATIONS = [
    # Probe (a): Analyst minus Operations minus Finance isolates Legal.
    _probe_population(
        [("Operations", "Analyst", "run-1", 5), ("Finance", "Analyst", "run-1", 5),
         ("Legal", "Analyst", "run-1", 2)]
    ),
    # Probe (b): tenant-wide Operations minus run-1 Operations isolates run-2.
    _probe_population(
        [("Operations", "Analyst", "run-1", 5), ("Operations", "Analyst", "run-2", 2)]
    ),
    # One role spans two runs.
    _probe_population(
        [("Operations", "Analyst", "run-1", 5), ("Finance", "Analyst", "run-2", 5),
         ("Finance", "Manager", "run-2", 5)]
    ),
    # Two crossing groupings over a balanced cohort.
    _probe_population(
        [("Operations", "Analyst", "run-1", 6), ("Operations", "Manager", "run-1", 6),
         ("Finance", "Analyst", "run-1", 6), ("Finance", "Manager", "run-1", 3),
         ("Finance", "Analyst", "run-2", 5), ("Legal", "Manager", None, 1)]
    ),
    *(_random_population(seed) for seed in range(8)),
]


def _published_populations(
    rows: list[CohortParticipantRow],
    disclosed_kinds: set[tuple[str, str]],
    small_counts: list[tuple[int, int]],
) -> tuple[dict[str, set[frozenset[str]]], set[frozenset[str]]]:
    """People behind every published aggregate, from the synthetic ground truth.

    Returns the populations whose per-value counts are published, per attribute
    (bands count every scored person; a dimension counts the people scored on
    it), and the populations whose size is published (funnel scored, n,
    dimension scored counts). Appends each published per-value count of 1 to 4
    with the size of the published population that holds it.
    """
    run_ids = sorted({row.run_id for row in rows if row.run_id is not None})
    with_values: dict[str, set[frozenset[str]]] = {}
    sizes: set[frozenset[str]] = set()
    for scope in (*run_ids, None):
        response = assemble_cohort_report(
            rows, run_ids=run_ids, run_id=scope, invited=0
        ).response
        scored = [
            row
            for row in rows
            if row.status == "scored" and (scope is None or row.run_id == scope)
        ]
        scope_kind = "tenant" if scope is None else "run"
        assert response.funnel.scored == len(scored)
        sizes.add(frozenset(row.session_id for row in scored))
        if response.deliverable_quality_bands is not None:
            assert response.deliverable_quality_bands.total() == len(scored)
            with_values.setdefault("band", set()).add(
                frozenset(row.session_id for row in scored)
            )
            small_counts.extend(
                (count, len(scored))
                for count in response.deliverable_quality_bands.model_dump().values()
                if 1 <= count <= 4
            )
            disclosed_kinds.add((scope_kind, "total"))
        for field, groups in (("unit", response.by_unit), ("role", response.by_role)):
            for group in groups:
                if group.suppressed:
                    continue
                members = [row for row in scored if getattr(row, field) == group.key]
                assert group.scored_participant_count == len(members)
                population = frozenset(row.session_id for row in members)
                with_values.setdefault("band", set()).add(population)
                sizes.add(population)
                assert group.deliverable_quality_bands is not None
                small_counts.extend(
                    (count, len(members))
                    for count in group.deliverable_quality_bands.model_dump().values()
                    if 1 <= count <= 4
                )
                assert group.dimension_distributions is not None
                assert group.dimension_scored_counts is not None
                for dimension, distribution in group.dimension_distributions.items():
                    small_counts.extend(
                        (count, group.dimension_scored_counts[dimension])
                        for count in distribution.model_dump().values()
                        if 1 <= count <= 4
                    )
                for dimension, count in group.dimension_scored_counts.items():
                    holders = frozenset(
                        row.session_id for row in members if dimension in row.dimension_scores
                    )
                    assert count == len(holders)
                    with_values.setdefault(dimension, set()).add(holders)
                    sizes.add(holders)
                disclosed_kinds.add((scope_kind, field))
    return with_values, sizes


def _sums_and_differences(
    populations: set[frozenset[str]],
    people: list[str],
) -> set[tuple[int, ...]]:
    """Each person's weight in every combination that adds or subtracts each population once."""
    reachable = {tuple(0 for _ in people)}
    for population in populations:
        indicator = tuple(1 if person in population else 0 for person in people)
        reachable |= {
            tuple(weight + sign * member for weight, member in zip(combination, indicator))
            for combination in reachable
            for sign in (1, -1)
        }
    return reachable


def test_no_combination_of_cohort_reports_gives_values_of_fewer_than_five_people() -> None:
    """Combinations of membership populations that isolate 1 to 4 people carry no values.

    The enumeration covers membership populations: funnel scored, units, roles
    and totals across scopes. A combination of per-value counts can still
    single out 1 to 4 people with one value, for example one Strong person in
    a published population of five; the policy publishes such counts by
    design. The test therefore checks each published per-value count of 1 to 4
    directly: it lies inside a published population of 5 or more.
    """
    disclosed_kinds: set[tuple[str, str]] = set()
    small_counts: list[tuple[int, int]] = []
    size_only_isolations = 0
    for rows in _PROPERTY_POPULATIONS:
        with_values, sizes = _published_populations(rows, disclosed_kinds, small_counts)
        people = sorted(row.session_id for row in rows if row.status == "scored")
        for attribute, populations in with_values.items():
            value_combinations = _sums_and_differences(populations, people)
            for combination in _sums_and_differences(populations | sizes, people):
                isolated = [person for person, weight in zip(people, combination) if weight]
                if 1 <= len(isolated) <= 4:
                    assert combination not in value_combinations, (attribute, isolated)
                    size_only_isolations += 1
    assert all(population >= REPORTING_FLOOR for _, population in small_counts), small_counts
    # Every kind of disclosure, size-only isolation and small per-value count occurs.
    assert disclosed_kinds == {
        (scope, field)
        for scope in ("run", "tenant")
        for field in ("unit", "role", "total")
    }
    assert size_only_isolations > 0
    assert small_counts


def test_a_band_difference_across_scopes_is_a_count_inside_a_published_population() -> None:
    rows = [
        _synthetic_person(
            index,
            unit="Operations",
            role="Analyst",
            run_id=run_id,
            band="strong" if index - first < strong else "developing",
        )
        for run_id, strong, first in (("run-a", 5, 0), ("run-b", 1, 10))
        for index in range(first, first + 10)
    ]
    run_a, run_b, tenant = (
        assemble_cohort_report(
            rows, run_ids=["run-a", "run-b"], run_id=scope, invited=0
        ).response
        for scope in ("run-a", "run-b", None)
    )

    for response in (run_a, run_b, tenant):
        assert not any(group.suppressed for group in (*response.by_unit, *response.by_role))
    assert run_a.deliverable_quality_bands is not None
    assert run_b.deliverable_quality_bands is not None
    assert tenant.deliverable_quality_bands is not None
    # Tenant strong minus run A strong is run B's own published strong count ...
    assert (
        tenant.deliverable_quality_bands.strong - run_a.deliverable_quality_bands.strong
        == run_b.deliverable_quality_bands.strong
        == 1
    )
    # ... inside the complement population of 10, which run B also publishes.
    assert tenant.funnel.scored - run_a.funnel.scored == 10 == run_b.funnel.scored


def test_an_attempt_group_across_runs_is_an_integrity_error() -> None:
    rows = [
        replace(
            _synthetic_person(index, unit="Operations", role="Analyst", run_id=run_id),
            attempt_group_id="group-1",
            attempt_index=index + 1,
        )
        for index, run_id in enumerate(("run-1", "run-2"))
    ]

    with pytest.raises(cohort_report.CohortReportStateError, match="across runs"):
        assemble_cohort_report(rows, run_ids=["run-1", "run-2"], run_id=None, invited=0)


def test_all_units_band_counts_are_absent_below_the_reporting_floor(client) -> None:
    for _ in range(4):
        _seed_cohort_session(status="scored", unit="Operations", levels={})

    payload = build_cohort_report("tenant_a").response.model_dump(mode="json")

    assert payload["funnel"]["scored"] == 4
    assert "deliverable_quality_bands" not in payload


def test_hiring_staff_can_read_tenant_cohort_report(
    client,
    hiring_specialist_headers,
    candidate_headers,
) -> None:
    response = client.get(
        "/v1/analytics/cohort-report",
        headers=hiring_specialist_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json() == {
        "funnel": {"invited": 0, "started": 0, "submitted": 0, "scored": 0},
        "retired_score_excluded_count": 0,
        "by_unit": [],
        "by_role": [],
    }
    forbidden = client.get(
        "/v1/analytics/cohort-report",
        headers=candidate_headers,
    )
    assert forbidden.status_code == 403


def test_cohort_report_returns_explicit_sanitized_state_error(
    client,
    admin_headers,
) -> None:
    _seed_cohort_session(status="scored", unit="Operations", role="Analyst")

    response = client.get(
        "/v1/analytics/cohort-report",
        headers=admin_headers,
    )

    assert response.status_code == 409
    expected_detail = (
        "Cohort report data is inconsistent. Retry scoring for affected "
        "sessions or contact support."
    )
    assert response.json()["detail"] == expected_detail
    assert response.json()["error_detail"] == expected_detail
    assert "candidate-" not in response.text


@pytest.mark.parametrize("database", ["shared_postgresql", "isolated_sqlite"])
@pytest.mark.parametrize(
    ("policy_update", "error"),
    [
        ({"attempt_index": True}, "invalid participant metadata"),
        ({"attempt_index": False}, "invalid participant metadata"),
        ([], "invalid session policy"),
    ],
)
def test_the_loader_rejects_policy_json_types_alike_on_every_database(
    client,
    tmp_path,
    database: str,
    policy_update: dict[str, object] | list[object],
    error: str,
) -> None:
    session_id = create_frozen_session(status="active", policy={}).id
    with SessionLocal() as db:
        session = db.get(SessionModel, str(session_id))
        assert session is not None
        # SQLite reads a projected JSON true as 1; the loader checks the JSON type.
        session.policy = (
            {**session.policy, **policy_update}
            if isinstance(policy_update, dict)
            else policy_update
        )
        db.commit()
    if database == "isolated_sqlite":
        clear_engine_cache()
        migrate_tenant_to_isolated(
            UserContext(
                user_id="admin_tenant_a",
                organization_id="tenant_a",
                role="admin",
                org_slug="tenant-a",
            ),
            connection_url=f"sqlite+pysqlite:///{tmp_path / 'cohort.db'}",
        )
        assert get_engine_for_tenant("tenant_a").dialect.name == "sqlite"

    with pytest.raises(cohort_report.CohortReportStateError, match=error):
        build_cohort_report("tenant_a")


def test_cohort_report_returns_409_for_invalid_role_context_without_pii(
    client,
    admin_headers,
) -> None:
    private_marker = "candidate-private-role@example.test"
    create_frozen_session(
        status="active",
        candidate_id=private_marker,
        policy={"role_context": private_marker},
    )

    response = client.get(
        "/v1/analytics/cohort-report",
        headers=admin_headers,
    )

    expected_detail = (
        "Cohort report data is inconsistent. Retry scoring for affected "
        "sessions or contact support."
    )
    assert response.status_code == 409
    assert response.json()["detail"] == expected_detail
    assert response.json()["error_detail"] == expected_detail
    assert private_marker not in response.text


def test_cohort_report_returns_409_for_invalid_dimension_scores_without_pii(
    client,
    admin_headers,
) -> None:
    private_marker = "candidate-private-score@example.test"
    session_id = _seed_cohort_session(
        status="scored",
        levels={},
    )
    with SessionLocal() as db:
        score = db.execute(
            select(ScoreResultModel).where(
                ScoreResultModel.session_id == session_id
            )
        ).scalar_one()
        score.dimension_scores = {"delegation": private_marker}
        db.commit()

    response = client.get(
        "/v1/analytics/cohort-report",
        headers=admin_headers,
    )

    expected_detail = (
        "Cohort report data is inconsistent. Retry scoring for affected "
        "sessions or contact support."
    )
    assert response.status_code == 409
    assert response.json()["detail"] == expected_detail
    assert response.json()["error_detail"] == expected_detail
    assert private_marker not in response.text


def test_cohort_report_returns_sanitized_integration_error_without_pii(
    client,
    admin_headers,
    caplog,
    monkeypatch,
) -> None:
    private_marker = "candidate-private@example.test"

    def unavailable_data_plane(_tenant_id: str):
        raise OperationalError(
            "cohort-select",
            {},
            RuntimeError(f"database failure for {private_marker}"),
        )

    monkeypatch.setattr(
        cohort_report,
        "get_session_for_tenant",
        unavailable_data_plane,
    )
    caplog.clear()

    response = client.get(
        "/v1/analytics/cohort-report",
        headers=admin_headers,
    )

    expected_detail = (
        "Cohort report data is temporarily unavailable. Retry the request "
        "or contact support."
    )
    assert response.status_code == 503
    assert response.json()["detail"] == expected_detail
    assert response.json()["error_detail"] == expected_detail
    assert private_marker not in response.text
    assert private_marker not in caplog.text
