from app.services.cowork_session import is_cowork_workspace_session


def test_cowork_workspace_session_requires_explicit_canonical_runtime() -> None:
    assert is_cowork_workspace_session(
        {"workspace_runtime": "candidate_workspace"}
    )
    assert not is_cowork_workspace_session(
        {"assessment_type": "pro_intake_kickoff_v1"}
    )
    assert not is_cowork_workspace_session(
        {"workspace_modes": ["cowork"]},
    )
    assert not is_cowork_workspace_session({})


def test_cowork_workspace_session_predicate_excludes_simulator_assessments() -> None:
    assert not is_cowork_workspace_session(
        {
            "workspace_runtime": "candidate_workspace",
            "assessment_type": "assessment_core_task_assessment_v1",
        }
    )
    assert not is_cowork_workspace_session(
        {
            "workspace_runtime": "candidate_workspace",
            "assessment_type": "assessment_survey_signal_assessment_v1",
        }
    )
    assert not is_cowork_workspace_session(
        {
            "assessment_type": "assessment_core_task_assessment_v1",
            "workspace_modes": ["cowork"],
        },
    )
