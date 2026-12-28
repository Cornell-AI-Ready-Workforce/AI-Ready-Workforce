from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
import requests

from app.services.assessment_runs import assessment_event_coverage


ROOT = Path(__file__).resolve().parents[3]
SCRIPT_PATH = ROOT / "apps" / "api" / "scripts" / "assessment_run_smoke.py"
RUN_LEVEL_EVENTS_WITHOUT_AI_INTERACTION = [
    {"event_type": "candidate_preflight_acknowledged"},
    {"event_type": "session_started"},
    {"event_type": "python_code_run"},
    {"event_type": "dashboard_action"},
    {"event_type": "ai_prompt_sent"},
    {"event_type": "session_submitted"},
]


def _load_module():
    spec = importlib.util.spec_from_file_location(
        "ws12_assessment_run_smoke",
        SCRIPT_PATH,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_launch_token_is_extracted_from_participant_url() -> None:
    module = _load_module()

    assert (
        module.extract_launch_token(
            "/assessment/start?token=launch-secret&source=batch"
        )
        == "launch-secret"
    )

    with pytest.raises(RuntimeError, match="missing token"):
        module.extract_launch_token("/assessment/start")


def test_smoke_posts_only_candidate_preflight_intent() -> None:
    module = _load_module()

    event_types = {
        event["event_type"] for event in module.candidate_events()
    }

    assert event_types == {
        "candidate_preflight_acknowledged",
        "preflight_completed",
    }


@pytest.mark.parametrize(
    "tenant_id,environment_user,options,expected_user",
    [
        ("org_aiw-demo", None, [], "aiw_demo_admin"),
        ("tenant_a", None, [], "generation-operator"),
        ("org_aiw-demo", "configured", [], "configured"),
        ("org_aiw-demo", "configured", ["--user-id", "explicit"], "explicit"),
    ],
)
def test_assessment_smoke_bootstrap_user(monkeypatch, tenant_id, environment_user, options, expected_user):
    from unittest.mock import Mock
    from scripts import generation_tooling

    module = _load_module()
    monkeypatch.delenv("AIW_API_TOKEN", raising=False)
    monkeypatch.delenv("AIW_GENERATION_OPERATOR_USER_ID", raising=False)
    if environment_user is not None:
        monkeypatch.setenv("AIW_GENERATION_OPERATOR_USER_ID", environment_user)
    args = module._parser().parse_args(["--tenant-id", tenant_id, "--bootstrap-token", "test", *options])
    issue_token = Mock(side_effect=RuntimeError("stop at bootstrap"))
    monkeypatch.setattr(generation_tooling, "issue_role_token", issue_token)

    with pytest.raises(RuntimeError, match="stop at bootstrap"):
        module.run_smoke(args)
    assert issue_token.call_args.kwargs["user_id"] == expected_user


def test_run_level_ai_interaction_fails_without_message_or_changeset() -> None:
    coverage, missing = assessment_event_coverage(
        RUN_LEVEL_EVENTS_WITHOUT_AI_INTERACTION
    )

    assert coverage < 1.0
    assert missing == ["assistant_interaction"]


def test_workspace_completion_fails_when_selection_remains_incomplete() -> None:
    module = _load_module()

    class _CandidateClient:
        def get(self, path: str, *, step: str) -> dict:
            if path.endswith("/workspace/progress"):
                return {
                    "deliverables": [
                        {
                            "key": "decision_memo",
                            "eligible_artifact_ids": ["artifact-1"],
                        }
                    ]
                }
            if path.endswith("/workspace/artifacts/artifact-1"):
                return {
                    "format": "text",
                    "latest_revision": {
                        "revision_id": "00000000-0000-4000-8000-000000000101",
                        "content_hash": "1" * 64,
                        "content": "Seeded decision memo.",
                    }
                }
            raise AssertionError(f"unexpected GET {path} ({step})")

        def post(self, *args, **kwargs) -> dict:
            return {"artifact": {"artifact_id": "artifact-1"}}

        def request(self, *args, **kwargs) -> dict:
            return {"selected_artifact_id": None}

    with pytest.raises(
        RuntimeError,
        match="deliverable did not link: decision_memo",
    ):
        module.complete_required_workspace_deliverables(
            _CandidateClient(),
            session_id="session-1",
        )


@pytest.mark.parametrize("save_status,debrief_status", [(201, 200), (409, 200), (201, 503)])
def test_smoke_completes_required_deliverables_before_submit_and_uses_poll_deadlines(
    monkeypatch: pytest.MonkeyPatch,
    save_status: int,
    debrief_status: int,
) -> None:
    module = _load_module()
    args = module._parser().parse_args(
        ["--bootstrap-token", "bootstrap-token"]
    )
    observed: dict[str, float] = {}
    candidate_actions: list[str] = []
    artifact_ids = {
        "decision_memo": "00000000-0000-4000-8000-000000000001",
        "stakeholder_note": "00000000-0000-4000-8000-000000000002",
    }
    revision_ids = {
        "decision_memo": "00000000-0000-4000-8000-000000000101",
        "stakeholder_note": "00000000-0000-4000-8000-000000000102",
    }

    class _AdminClient:
        def get(self, path: str, *, step: str) -> dict:
            if path == "/health":
                return {"status": "ok"}
            if path == "/v1/workers/health":
                return {"overall_status": "ok"}
            if path == "/v1/assessment-runs/run-1":
                return {
                    "participants": [
                        {"id": "participant-1", "status": "scored"}
                    ]
                }
            raise AssertionError(f"unexpected admin GET {path} ({step})")

        def post(
            self,
            path: str,
            *,
            expected_status: int,
            step: str,
            json_payload: dict | None = None,
        ) -> dict:
            if path == "/v1/assessment-runs/run-1/participants":
                return {
                    "id": "participant-1",
                    "start_url": "/assessment/start?token=launch-secret",
                }
            if path == "/v1/assessment-launch":
                return {
                    "session_id": "session-1",
                    "access_token": "candidate-token",
                }
            raise AssertionError(
                f"unexpected admin POST {path} ({expected_status}, {step}, "
                f"{json_payload})"
            )

        def poll_job(
            self,
            job_id: str,
            *,
            deadline_seconds: float,
            interval_seconds: float,
        ) -> dict:
            assert job_id == "score-job-1"
            observed["score"] = deadline_seconds
            assert interval_seconds == 1.0
            return {"status": "completed"}

    class _CandidateClient:
        def get(self, path: str, *, step: str) -> dict:
            if path == "/v1/sessions/session-1/workspace/progress":
                candidate_actions.append("read progress")
                return {
                    "deliverables": [
                        {
                            "key": deliverable_key,
                            "label": deliverable_key.replace("_", " ").title(),
                            "selected_artifact_id": None,
                            "eligible_artifact_ids": [artifact_id],
                        }
                        for deliverable_key, artifact_id in artifact_ids.items()
                    ]
                }
            if "/workspace/artifacts/" in path:
                artifact_id = path.rsplit("/", 1)[-1]
                deliverable_key = next(
                    key
                    for key, expected_artifact_id in artifact_ids.items()
                    if expected_artifact_id == artifact_id
                )
                candidate_actions.append(f"read {deliverable_key}")
                return {
                    "artifact_id": artifact_id,
                    "latest_revision_id": revision_ids[deliverable_key],
                    "format": "text",
                    "latest_revision": {
                        "revision_id": revision_ids[deliverable_key],
                        "content": f"Seeded {deliverable_key} draft.",
                        "content_hash": (
                            str(list(artifact_ids).index(deliverable_key) + 1)
                            * 64
                        ),
                    },
                }
            if path == "/v1/sessions/session-1/score-preflight":
                candidate_actions.append("read score preflight")
                return {"status": "ready"}
            raise AssertionError(f"unexpected candidate GET {path} ({step})")

        def post(
            self,
            path: str,
            *,
            expected_status: int,
            step: str,
            json_payload: dict | None = None,
        ) -> dict:
            if path.endswith("/revisions"):
                artifact_id = path.split("/")[-2]
                deliverable_key = next(
                    key
                    for key, expected_artifact_id in artifact_ids.items()
                    if expected_artifact_id == artifact_id
                )
                assert expected_status == 201
                assert json_payload is not None
                assert json_payload["base_revision_id"] == revision_ids[deliverable_key]
                assert json_payload["base_content_hash"] == (
                    str(list(artifact_ids).index(deliverable_key) + 1) * 64
                )
                assert "CS-101 requires immediate manager review" in json_payload["content"]
                candidate_actions.append(f"revise {deliverable_key}")
                return {"artifact": {"artifact_id": artifact_id}}
            assert path in {
                "/v1/sessions/session-1/events",
                "/v1/sessions/session-1/submit",
            }
            if path == "/v1/sessions/session-1/submit":
                candidate_actions.append("submit")
                return {"score_job_id": "score-job-1"}
            return {}

        def request(
            self,
            method: str,
            path: str,
            *,
            expected_status: int,
            step: str,
            json_payload: dict | None = None,
        ) -> dict:
            assert method == "PUT"
            assert expected_status == 200
            deliverable_key = path.split("/")[-2]
            assert path == (
                "/v1/sessions/session-1/workspace/deliverables/"
                f"{deliverable_key}/selection"
            )
            assert json_payload == {"artifact_id": artifact_ids[deliverable_key]}
            candidate_actions.append(f"select {deliverable_key}")
            return {
                "key": deliverable_key,
                "selected_artifact_id": artifact_ids[deliverable_key],
            }

    def _seed_bundle(client, manifest, organization_id, *, admin, smoke) -> dict:
        assert smoke is True
        assert (client, manifest, organization_id) == ("operator", args.manifest.resolve(), str(args.tenant_id))
        assert isinstance(admin, _AdminClient)
        return {"scenario_id": "scenario-1", "task_family_id": "family-1", "run_id": "run-1"}

    def response(status, payload):
        result = requests.Response()
        result.status_code = status
        result._content = json.dumps(payload).encode()
        return result

    debrief_responses = iter([
        response(409, {"detail": "self_assessment_required"}),
        response(debrief_status, {"session_id": "session-1"} if debrief_status == 200 else {"detail": "feedback_unavailable"}),
    ])

    def get_debrief(url, *, headers, timeout):
        assert url == f"{args.base_url}/v1/assessment-sessions/session-1/debrief"
        assert headers == {"Authorization": "Bearer candidate-token"}
        candidate_actions.append("read debrief")
        return next(debrief_responses)

    def post_self_assessment(url, *, headers, json, timeout):
        assert url == f"{args.base_url}/v1/assessment-sessions/session-1/self-assessment"
        assert headers == {"Authorization": "Bearer candidate-token"}
        assert json == {"rating": 3, "comment": None}
        candidate_actions.append("save self assessment")
        return response(save_status, {"detail": "self_assessment_already_recorded"})

    monkeypatch.setattr(requests, "get", get_debrief)
    monkeypatch.setattr(requests, "post", post_self_assessment)
    monkeypatch.setattr(module, "client_from_args", lambda parsed: _AdminClient())
    monkeypatch.setattr(module, "operator_client", lambda base_url: "operator")
    monkeypatch.setattr(module, "seed_bundle", _seed_bundle)
    monkeypatch.setattr(module, "PipelineClient", lambda **kwargs: _CandidateClient())

    if debrief_status != 200:
        with pytest.raises(RuntimeError, match='status=503$'):
            module.run_smoke(args)
        return
    result = module.run_smoke(args)

    assert args.poll_deadline_seconds == 360.0
    assert candidate_actions == [
        "read progress",
        "read decision_memo",
        "revise decision_memo",
        "select decision_memo",
        "read stakeholder_note",
        "revise stakeholder_note",
        "select stakeholder_note",
        "read score preflight",
        "submit",
        "read debrief",
        "save self assessment",
        "read debrief",
    ]
    assert observed == {"score": 360.0}
    assert (result["scenario_id"], result["run_id"], result["score_status"]) == ("scenario-1", "run-1", "completed")


@pytest.mark.parametrize("participant_status", ["pending", "scored"])
def test_smoke_errors_omit_participant_and_debrief_data(monkeypatch, capsys, participant_status):
    from unittest.mock import Mock

    module = _load_module()
    admin, candidate = Mock(), Mock()
    admin.post.side_effect = [{"id": "p", "start_url": "/start?token=secret"},
                              {"session_id": "expected", "access_token": "token"}]
    private = {"email": "private@example.test", "start_url": "/start?token=secret", "session_id": "wrong"}
    admin.get.side_effect = [{}, {"overall_status": "ok"},
                             {"participants": [dict(private, id="p", status=participant_status)]}]
    candidate.get.return_value = {"status": "ready"}
    candidate.post.return_value = {"score_job_id": "job"}
    response = Mock(status_code=200)
    response.json.return_value = private
    monkeypatch.setattr("sys.argv", ["smoke"])
    for name, result in {"client_from_args": admin, "operator_client": Mock(), "PipelineClient": candidate,
                         "seed_bundle": {"run_id": "r"}, "complete_required_workspace_deliverables": None,
                         "request_candidate_debrief": response}.items():
        monkeypatch.setattr(module, name, Mock(return_value=result))
    assert module.main() == 1
    error = capsys.readouterr().err
    assert "private@" not in error and "/start" not in error and "secret" not in error
    assert "expected" in error


def test_candidate_request_failure_omits_response_body(monkeypatch):
    from unittest.mock import Mock
    from scripts.generation_tooling import PipelineClient

    monkeypatch.setattr(requests, "request", Mock(return_value=Mock(status_code=409, text="/start?token=secret")))
    with pytest.raises(RuntimeError, match="status=409") as error:
        PipelineClient(base_url="http://local.test", token="test").get("/v1/session", step="read session")
    assert "secret" not in str(error.value)


def test_failed_score_job_omits_error_detail(monkeypatch):
    from unittest.mock import Mock
    from scripts.generation_tooling import PipelineClient

    client = PipelineClient(base_url="http://local.test", token="test")
    monkeypatch.setattr(client, "get", Mock(return_value={"status": "failed", "error_detail": "private@example.test"}))
    with pytest.raises(RuntimeError, match="job score failed") as error:
        client.poll_job("score", deadline_seconds=1, interval_seconds=1)
    assert "private@" not in str(error.value)
