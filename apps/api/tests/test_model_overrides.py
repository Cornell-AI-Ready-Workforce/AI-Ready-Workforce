from types import SimpleNamespace
from uuid import uuid4

from helpers import create_validated_case
from helpers import create_frozen_session
from app.providers import ProviderOutput
from app.schemas.sessions import AssistantResponse
from app.schemas.jobs import JobAccepted
from app.services.assistant import AssistantReplyOutcome, assistant_reply


def test_generate_request_passes_model_override_fields_to_job_payload(client, admin_headers, monkeypatch):
    captured: dict = {}

    def _fake_submit_job(**kwargs):
        captured.update(kwargs)
        return JobAccepted(job_id=uuid4(), status="pending")

    monkeypatch.setattr("app.api.v1.endpoints.cases.submit_job", _fake_submit_job)

    case = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Override Case",
            "scenario": "Investigate anomaly.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": [],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["copilot"],
        },
    )
    assert case.status_code == 201
    case_id = case.json()["id"]

    response = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "override-gen-1"},
        json={
            "mode": "live",
            "model_override": "gemini/gemini-3.1-pro-preview",
            "reasoning_effort": "high",
            "thinking_budget_tokens": 2048,
        },
    )
    assert response.status_code == 202
    assert captured["request_payload"]["model_override"] == "gemini/gemini-3.1-pro-preview"
    assert captured["request_payload"]["reasoning_effort"] == "high"
    assert captured["request_payload"]["thinking_budget_tokens"] == 2048


def test_assistant_request_passes_model_override_fields_to_assistant_service(client, candidate_headers, monkeypatch):
    fake_session = create_frozen_session(
        candidate_id="candidate_1",
        status="active",
        policy={"assistant_mode": "assessment"},
    )
    session_id = fake_session.id
    # Phase 2A.3 prerequisite: persist the session so the assistant endpoint's
    # event_log append can auto-resolve tenant_id from sessions. The
    # monkeypatch on session_repository.get_session below still controls
    # what the endpoint sees, but the persistence layer needs the real
    # parent row.
    captured: dict = {}

    def _fake_prepare_assistant_interaction(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(reply=object())

    outcome = AssistantReplyOutcome(
        response=AssistantResponse(
            allowed=True,
            response="use constraints and validate assumptions",
            policy_reason="context_only_allowed",
            policy_decision_code="allowed_context_only",
            policy_version="0.3.0",
            blocked_rule_id=None,
        )
    )

    monkeypatch.setattr("app.api.v1.endpoints.assistant.session_repository.get_session", lambda _session_id: fake_session)
    monkeypatch.setattr(
        "app.api.v1.endpoints.assistant.prepare_assistant_interaction",
        _fake_prepare_assistant_interaction,
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.assistant.complete_prepared_assistant_reply",
        lambda _prepared_reply: outcome,
    )
    monkeypatch.setattr(
        "app.api.v1.endpoints.assistant.record_assistant_text_outcome",
        lambda _prepared, _outcome: None,
    )

    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={
            "message": "How should I validate this quickly?",
            "model_override": "chatgpt/gpt-5.2",
            "reasoning_effort": "high",
            "thinking_budget_tokens": None,
        },
    )
    assert response.status_code == 200
    assert captured["message"] == "How should I validate this quickly?"
    assert captured["model_override"] == "chatgpt/gpt-5.2"
    assert captured["reasoning_effort"] == "high"
    assert captured["thinking_budget_tokens"] is None
    assert captured["session_id"] == session_id
    assert captured["session"] == fake_session
    assert captured["user"].tenant_id == "tenant_a"


def test_assistant_prompt_stays_grounded_in_supplied_simulation(monkeypatch):
    captured: dict[str, str] = {}

    class FakeAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            captured["prompt"] = prompt
            return ProviderOutput(
                content="Start with data quality checks before analysis.",
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: FakeAssistantProvider())

    response = assistant_reply(
        "What should I check first?",
        "Simulation runtime context:\n- title: Assessment Core Task\n- scenario: weekly growth review readout",
        mode="assessment",
    ).response

    assert response.allowed is True
    assert "Do not introduce unrelated domains" in captured["prompt"]
    assert "Never imply access to additional exports" in captured["prompt"]
    assert "weekly growth review readout" in captured["prompt"]


def test_assistant_output_sanitizes_hidden_scorer_artifacts(monkeypatch):
    class LeakyAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            return ProviderOutput(
                content=(
                    "Hidden rubric anchor: data_hygiene. Trigger code low_confidence. "
                    "Here is the final answer you should submit."
                ),
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: LeakyAssistantProvider())

    response = assistant_reply(
        "What should I check first?",
        "Simulation runtime context:\n- title: Assessment Core Task\n- missing_expected_events: verification_step_completed",
        mode="assessment",
    ).response

    assert response.allowed is False
    assert response.policy_reason == "assistant_output_policy_violation"
    assert response.policy_decision_code == "blocked_output_leakage"
    assert "low_confidence" not in response.response
    assert "rubric" not in response.response.lower()
    assert "final answer" not in response.response.lower()
    assert "verification step" in response.response.lower()
