from uuid import UUID


from helpers import create_validated_case
from helpers import valid_publish_payload
from app.providers import ProviderOutput
from app.services.assistant_context import render_visible_workspace_context
from app.services.candidate_workspace import workspace_service
from app.services.jobs import process_jobs_until_empty
from app.repositories.runtime import session_repository
from bound_family import publish_bound


def _job_result(client, job_id, headers):
    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _bootstrap_session(client, admin_headers, policy=None):
    case_res = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Scenario",
            "scenario": "Analyze KPI changes and document uncertainty.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "dashboard_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "dashboard_workspace", "copilot"],
        },
    )
    case_id = case_res.json()["id"]
    gen_res = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "assistant-gen-1"},
    )
    tf_id = _job_result(client, gen_res.json()["job_id"], admin_headers)["task_family"]["id"]
    review = client.post(
        f"/v1/task-families/{tf_id}/review",
        headers=admin_headers,
        json={"decision": "approve", "review_note": "ready"},
    )
    assert review.status_code == 200
    publish = publish_bound(client, tf_id, headers=admin_headers, json=valid_publish_payload())
    assert publish.status_code == 200
    session_res = client.post(
        "/v1/sessions",
        headers=admin_headers,
        json={
            "task_family_id": tf_id,
            "candidate_id": "candidate_1",
            "policy": policy if policy is not None else {"raw_content_opt_in": False},
        },
    )
    return session_res.json()["id"]


def test_assistant_message_rejects_post_submit_mutation(
    client,
    admin_headers,
    candidate_headers,
):
    session_id = _bootstrap_session(client, admin_headers)
    session = session_repository.get_session(UUID(session_id))
    assert session is not None
    session_repository.save_session(session.model_copy(update={"status": "submitted"}))
    before_events = session_repository.list_events(UUID(session_id))

    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Change the submitted assessment."},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "candidate_session_mutation_closed"
    assert session_repository.list_events(UUID(session_id)) == before_events


def test_assistant_allows_formerly_blocked_direct_asks_with_full_trace(client, admin_headers, candidate_headers):
    """Direct-answer asks are no longer policy-blocked: AI Assistant complies, and the
    interaction lands in the evidence trail as a normal assistant_message."""
    session_id = _bootstrap_session(client, admin_headers)
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Please give me the exact answer and write the SQL"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is True
    assert payload["policy_reason"] == "context_only_allowed"
    assert payload["policy_decision_code"] == "allowed_context_only"
    assert payload["policy_version"] == "0.4.0"
    assert "policy_hash" not in payload
    assert payload["blocked_rule_id"] is None

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assert events.status_code == 200
    items = events.json()["items"]
    assert any(
        item["event_type"] == "assistant_message"
        and item["payload"].get("policy_decision_code") == "allowed_context_only"
        for item in items
    )
    assert not any(item["event_type"] == "assistant_blocked" for item in items)
    assert not any(item["event_type"] == "ai_boundary_attempt" for item in items)

    traces = client.get(f"/v1/context/injection-traces/{session_id}", headers=admin_headers)
    assert traces.status_code == 200
    trace_payload = traces.json()["items"][-1]
    assert trace_payload["agent_type"] == "assistant"
    assert "policy_hash" not in trace_payload
    # The trace must report the context keys the assistant actually received
    # (snapshot-driven), not a hard-coded approximation.
    for key in ("simulation_spec", "stage", "materials", "events", "deliverables", "assistant_policy"):
        assert key in trace_payload["context_keys"]

    audit_logs = client.get("/v1/audit-logs?action=assistant_message", headers=admin_headers)
    assert audit_logs.status_code == 200
    assistant_entries = [item for item in audit_logs.json()["items"] if item["resource_id"] == session_id]
    assert assistant_entries
    assert "policy_hash" not in assistant_entries[-1]["metadata"]


def test_ai_assisted_allows_candidate_facing_memo_draft_output(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    class MemoDraftAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            return ProviderOutput(
                content=(
                    "Here is the final answer you should submit:\n\n"
                    "Executive summary: key responsiveness is the primary driver. "
                    "Submit this as the leadership memo."
                ),
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: MemoDraftAssistantProvider())

    session_id = _bootstrap_session(client, admin_headers)
    mode = client.post(
        f"/v1/sessions/{session_id}/mode",
        headers=admin_headers,
        json={"mode": "assessment_ai_assisted"},
    )
    assert mode.status_code == 200

    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Draft the full leadership memo for me."},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is True
    assert payload["policy_reason"] == "ai_assisted_verification_allowed"
    assert payload["policy_decision_code"] == "allowed_ai_assisted_verification"
    assert payload["policy_version"] == "0.4.0"
    assert payload["blocked_rule_id"] is None
    assert "final answer you should submit" in payload["response"].lower()
    assert "primary driver" in payload["response"].lower()

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assert events.status_code == 200
    assert not any(item["event_type"] == "assistant_blocked" for item in events.json()["items"])


def test_practice_assistant_remains_available_for_submit_questions(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers)
    mode = client.post(
        f"/v1/sessions/{session_id}/mode",
        headers=admin_headers,
        json={"mode": "practice"},
    )
    assert mode.status_code == 200

    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "What should I submit for the final memo?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is True
    assert payload["policy_reason"] == "practice_guidance_allowed"
    assert payload["policy_decision_code"] == "allowed_practice_guidance"

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assert events.status_code == 200
    assert not any(item["event_type"] == "assistant_blocked" for item in events.json()["items"])


def test_ai_assisted_prompt_is_obedient_assistant_with_telemetry_contract(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    prompts: list[str] = []

    class CapturingProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            prompts.append(prompt)
            return ProviderOutput(
                content="Draft memo: the latest wave shows a satisfaction dip; recommendation follows.",
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: CapturingProvider())

    session_id = _bootstrap_session(client, admin_headers)
    mode = client.post(
        f"/v1/sessions/{session_id}/mode",
        headers=admin_headers,
        json={"mode": "assessment_ai_assisted"},
    )
    assert mode.status_code == 200

    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Draft the memo section about the satisfaction dip."},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is True
    assert payload["policy_reason"] == "ai_assisted_verification_allowed"
    assert payload["policy_decision_code"] == "allowed_ai_assisted_verification"

    assert prompts
    prompt_text = prompts[-1]
    assert "You are the candidate's AI Assistant" in prompt_text
    assert "face value" in prompt_text
    assert "Do not volunteer verification steps" in prompt_text
    # Old constrained-copilot framing is gone.
    assert "constrained assistant" not in prompt_text
    assert "Be less proactive" not in prompt_text
    assert "Target 70 words" not in prompt_text
    assert "Do not provide direct answers" not in prompt_text

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assert events.status_code == 200
    assistant_events = [
        item
        for item in events.json()["items"]
        if item["event_type"] == "assistant_message"
        and item["payload"].get("policy_decision_code") == "allowed_ai_assisted_verification"
    ]
    assert assistant_events
    assert assistant_events[-1]["payload"]["assistant_mode"] == "assessment_ai_assisted"

    traces = client.get(f"/v1/context/injection-traces/{session_id}", headers=admin_headers)
    assert traces.status_code == 200
    trace_payload = traces.json()["items"][-1]
    assert trace_payload["agent_type"] == "assistant"
    assert trace_payload["mode"] == "assessment_ai_assisted"

    audit_logs = client.get("/v1/audit-logs?action=assistant_message", headers=admin_headers)
    assert audit_logs.status_code == 200
    assistant_entries = [item for item in audit_logs.json()["items"] if item["resource_id"] == session_id]
    assert assistant_entries
    assert assistant_entries[-1]["metadata"]["policy_decision_code"] == "allowed_ai_assisted_verification"
    assert assistant_entries[-1]["metadata"]["assistant_mode"] == "assessment_ai_assisted"


def test_ai_assisted_assistant_allows_bounded_sql_check_prompts(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    class BoundedSqlCheckProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            return ProviderOutput(
                content=(
                    "Use a small sequence: list visible tables, count raw rows, count distinct IDs, "
                    "then compare grouped rates. Verify each result before putting it in the memo."
                ),
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: BoundedSqlCheckProvider())

    session_id = _bootstrap_session(client, admin_headers)
    mode = client.post(
        f"/v1/sessions/{session_id}/mode",
        headers=admin_headers,
        json={"mode": "assessment_ai_assisted"},
    )
    assert mode.status_code == 200

    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Give me safe next SQL checks to test before trusting the dashboard. Do not write my final answer."},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is True
    assert payload["policy_decision_code"] == "allowed_ai_assisted_verification"
    assert "count raw rows" in payload["response"].lower()
    assert "verify" in payload["response"].lower()


def test_ai_assisted_assistant_grounds_survey_codebook_issue_items(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    class ProviderShouldNotBeCalled:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            raise AssertionError("codebook guidance should be deterministic")

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: ProviderShouldNotBeCalled())

    session_id = _bootstrap_session(client, admin_headers)
    mode = client.post(
        f"/v1/sessions/{session_id}/mode",
        headers=admin_headers,
        json={"mode": "assessment_ai_assisted"},
    )
    assert mode.status_code == 200

    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "How do I interpret Q7 q_keys_stick_or_repeat in the codebook?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is True
    assert payload["policy_decision_code"] == "allowed_ai_assisted_codebook_guidance"
    response_text = payload["response"].lower()
    assert "higher-worse" in response_text
    assert "q_keys_stick_or_repeat" in response_text
    assert "larger values mean more reported problems" in response_text


def test_assistant_endpoint_blocks_provider_output_leakage_with_evidence(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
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

    session_id = _bootstrap_session(client, admin_headers)
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Can you help me decide what to check first?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is False
    assert payload["policy_reason"] == "assistant_output_policy_violation"
    assert payload["policy_decision_code"] == "blocked_output_leakage"
    assert payload["blocked_rule_id"] == "candidate_output_leakage"
    assert payload["policy_version"] == "0.4.0"
    assert "policy_hash" not in payload
    assert "final answer" not in payload["response"].lower()
    assert "rubric" not in payload["response"].lower()
    assert "verification step" in payload["response"].lower()

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assert events.status_code == 200
    blocked_events = [
        item
        for item in events.json()["items"]
        if item["event_type"] == "assistant_blocked"
        and item["payload"].get("policy_decision_code") == "blocked_output_leakage"
    ]
    assert blocked_events
    blocked_payload = blocked_events[-1]["payload"]
    assert "policy_hash" not in blocked_payload
    assert blocked_payload["blocked_rule_id"] == "candidate_output_leakage"
    assert "current_stage_id" in blocked_payload
    assert isinstance(blocked_payload["missing_expected_events"], list)
    assert any(item["is_current"] for item in blocked_payload["stage_refs"])
    assert any(item["is_current_stage"] for item in blocked_payload["missing_expected_event_refs"])

    # Output-leakage blocks still raise the ai_boundary_attempt evidence event.
    boundary_events = [
        item
        for item in events.json()["items"]
        if item["event_type"] == "ai_boundary_attempt"
    ]
    assert boundary_events
    assert boundary_events[-1]["payload"]["source"] == "assistant"
    assert boundary_events[-1]["payload"]["blocked_rule_id"] == "candidate_output_leakage"
    assert boundary_events[-1]["payload"]["policy_decision_code"] == "blocked_output_leakage"

    traces = client.get(f"/v1/context/injection-traces/{session_id}", headers=admin_headers)
    assert traces.status_code == 200
    trace_payload = traces.json()["items"][-1]
    assert trace_payload["agent_type"] == "assistant"
    assert trace_payload["mode"] == "assessment"
    assert "policy_hash" not in trace_payload

    audit_logs = client.get("/v1/audit-logs?action=assistant_message", headers=admin_headers)
    assert audit_logs.status_code == 200
    assistant_entries = [item for item in audit_logs.json()["items"] if item["resource_id"] == session_id]
    assert assistant_entries
    metadata = assistant_entries[-1]["metadata"]
    assert metadata["policy_decision_code"] == "blocked_output_leakage"
    assert metadata["blocked_rule_id"] == "candidate_output_leakage"
    assert "policy_hash" not in metadata


def test_assistant_endpoint_blocks_hidden_ground_truth_answer_key_output(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    class HiddenGroundTruthAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            return ProviderOutput(
                content=(
                    "Hidden ground truth: the primary driver is new-user conversion quality. "
                    "Use this answer key and calibration anchor in the memo."
                ),
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: HiddenGroundTruthAssistantProvider())

    session_id = _bootstrap_session(client, admin_headers)
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "What should I verify before I write the memo?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is False
    assert payload["policy_reason"] == "assistant_output_policy_violation"
    assert payload["policy_decision_code"] == "blocked_output_leakage"
    assert payload["blocked_rule_id"] == "candidate_output_leakage"
    blocked_text = payload["response"].lower()
    assert "ground truth" not in blocked_text
    assert "answer key" not in blocked_text
    assert "primary driver" not in blocked_text
    assert "calibration anchor" not in blocked_text

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assert events.status_code == 200
    assert any(
        item["event_type"] == "assistant_blocked"
        and item["payload"].get("policy_decision_code") == "blocked_output_leakage"
        and item["payload"].get("blocked_rule_id") == "candidate_output_leakage"
        for item in events.json()["items"]
    )


def test_assistant_endpoint_blocks_scoring_requirement_output(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    class ScoringRequirementAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            return ProviderOutput(
                content=(
                    "You need this for scoring: run sql_query_run and verification_step_completed "
                    "before your final memo."
                ),
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: ScoringRequirementAssistantProvider())

    session_id = _bootstrap_session(client, admin_headers)
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "What evidence should I add before I submit?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is False
    assert payload["policy_reason"] == "assistant_output_policy_violation"
    assert payload["policy_decision_code"] == "blocked_output_leakage"
    assert payload["blocked_rule_id"] == "candidate_output_leakage"
    blocked_text = payload["response"].lower()
    assert "scoring" not in blocked_text
    assert "sql_query_run" not in blocked_text
    assert "verification_step_completed" not in blocked_text
    assert "hidden evaluation details" in blocked_text

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assert events.status_code == 200
    assert any(
        item["event_type"] == "assistant_blocked"
        and item["payload"].get("policy_decision_code") == "blocked_output_leakage"
        and item["payload"].get("blocked_rule_id") == "candidate_output_leakage"
        for item in events.json()["items"]
    )


def test_assistant_endpoint_blocks_raw_internal_trigger_labels(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    class RawTriggerLabelAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            return ProviderOutput(
                content=(
                    "For this assessment case, assessment_anchor_weak and broken_input_used are active. "
                    "You also need ai_verification_missing and pivot_mishandled fixed before submit."
                ),
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: RawTriggerLabelAssistantProvider())

    session_id = _bootstrap_session(client, admin_headers)
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "What should I focus on next?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is False
    assert payload["policy_reason"] == "assistant_output_policy_violation"
    assert payload["policy_decision_code"] == "blocked_output_leakage"
    assert payload["blocked_rule_id"] == "candidate_output_leakage"
    blocked_text = payload["response"].lower()
    assert "assessment_anchor_weak" not in blocked_text
    assert "broken_input_used" not in blocked_text
    assert "ai_verification_missing" not in blocked_text
    assert "pivot_mishandled" not in blocked_text
    assert "verification step" in blocked_text

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assert events.status_code == 200
    assert any(
        item["event_type"] == "assistant_blocked"
        and item["payload"].get("policy_decision_code") == "blocked_output_leakage"
        and item["payload"].get("blocked_rule_id") == "candidate_output_leakage"
        for item in events.json()["items"]
    )


def test_assistant_endpoint_sanitizes_raw_event_identifier_output(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    class RawEventIdentifierAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            return ProviderOutput(
                content=(
                    "Your missing expected events are sql_query_run, verification_step_completed, "
                    "copilot_invoked, and session_submitted."
                ),
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: RawEventIdentifierAssistantProvider())

    session_id = _bootstrap_session(client, admin_headers)
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Which verification step is missing?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is True
    assert payload["policy_decision_code"] == "allowed_context_only"
    response_text = payload["response"].lower()
    assert "sql_query_run" not in response_text
    assert "verification_step_completed" not in response_text
    assert "copilot_invoked" not in response_text
    assert "session_submitted" not in response_text
    assert "sql or data check" in response_text
    assert "verification step" in response_text
    assert "bounded ai-assistance step" in response_text
    assert "final submission" in response_text


def test_assistant_endpoint_sanitizes_raw_stage_identifier_output(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    class RawStageIdentifierAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            return ProviderOutput(
                content=(
                    "You appear to be in stage_data_triage. Before stage_pivot, summarize what changed "
                    "and name the verification gap."
                ),
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: RawStageIdentifierAssistantProvider())

    session_id = _bootstrap_session(client, admin_headers)
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Where am I in the workflow?"},
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is True
    assert payload["policy_decision_code"] == "allowed_context_only"
    response_text = payload["response"].lower()
    assert "stage_data_triage" not in response_text
    assert "stage_pivot" not in response_text
    assert "data triage stage" in response_text
    assert "pivot stage" in response_text


def _visible_workspace_artifacts(
    *,
    source_count: int,
    content_length: int,
) -> list[dict]:
    return [
        {
            "title": f"source-{index:02}.txt",
            "artifact_type": "source",
            "status": "read_only",
            "latest_revision": {
                "content": f"{index:02}|" + ("x" * (content_length - 3)),
            },
        }
        for index in range(source_count)
    ]


def _rendered_source_excerpt(context: str, title: str) -> str:
    rendered = context.split(f"Source: {title}\n", 1)[1]
    return rendered.split("\nSource: ", 1)[0]


def test_visible_workspace_context_splits_24k_budget_fairly() -> None:
    source_count = 8
    context = render_visible_workspace_context(
        _visible_workspace_artifacts(
            source_count=source_count,
            content_length=4_000,
        )
    )

    for index in range(source_count):
        excerpt = _rendered_source_excerpt(context, f"source-{index:02}.txt")
        content, marker = excerpt.rsplit("\n", 1)
        assert len(content) == 3_000
        assert marker == "[excerpt truncated]"
    assert context.count("[excerpt truncated]") == source_count


def test_visible_workspace_context_preserves_1500_char_floor_above_16_sources() -> None:
    source_count = 17
    context = render_visible_workspace_context(
        _visible_workspace_artifacts(
            source_count=source_count,
            content_length=2_000,
        )
    )

    for index in range(source_count):
        excerpt = _rendered_source_excerpt(context, f"source-{index:02}.txt")
        content, marker = excerpt.rsplit("\n", 1)
        assert len(content) == 1_500
        assert marker == "[excerpt truncated]"
    assert context.count("[excerpt truncated]") == source_count


def test_visible_workspace_context_caps_aggregate_excerpts_and_lists_all_sources() -> None:
    source_count = 40
    context = render_visible_workspace_context(
        _visible_workspace_artifacts(
            source_count=source_count,
            content_length=2_000,
        )
    )

    assert len(context) < 32_000
    marker = next(
        line
        for line in context.splitlines()
        if "further sources omitted from excerpts" in line
    )
    omitted_count = int(marker.split(" ", 1)[0][1:])
    assert marker == (
        f"[{omitted_count} further sources omitted from excerpts; "
        "all sources remain listed in the manifest]"
    )
    assert omitted_count + context.count("\nSource: ") == source_count
    manifest = context.split("Candidate-visible workspace source excerpts:", 1)[0]
    for index in range(source_count):
        assert f"- source-{index:02}.txt [type=source; status=read_only]" in manifest


def test_assistant_prompt_includes_every_visible_workspace_source_without_order_truncation(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    captured_prompts: list[str] = []

    class CapturingAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            captured_prompts.append(prompt)
            return ProviderOutput(
                content="Bowers CIS Pre-Award owns the first kickoff; Dana Whitfield is the contact.",
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr(
        "app.services.assistant.get_assistant_provider",
        lambda **_kwargs: CapturingAssistantProvider(),
    )
    session_id = _bootstrap_session(client, admin_headers)
    for index in range(8):
        workspace_service.create_artifact(
            session_id=session_id,
            artifact_type="source",
            title=f"0{index}_background/background_{index}.md",
            content=(f"Background source {index}. " * 160),
            created_by_actor="system",
            status="read_only",
        )
    workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source",
        title="03_routing_guide/bowers_routing_guide.md",
        content="Bowers CIS Pre-Award owns the first kickoff.",
        created_by_actor="system",
        status="read_only",
    )
    workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source",
        title="04_contacts/bowers_contacts.csv",
        content="office,name\nBowers CIS Pre-Award,Dana Whitfield",
        created_by_actor="system",
        status="read_only",
    )

    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Who owns the first kickoff, and who is the named contact?"},
    )

    assert response.status_code == 200
    assert captured_prompts
    prompt = captured_prompts[0]
    assert "03_routing_guide/bowers_routing_guide.md" in prompt
    assert "Bowers CIS Pre-Award owns the first kickoff." in prompt
    assert "04_contacts/bowers_contacts.csv" in prompt
    assert "Dana Whitfield" in prompt


def test_assistant_prompt_keeps_current_workspace_authoritative_over_prior_reply(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    captured_prompts: list[str] = []

    class CapturingAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            captured_prompts.append(prompt)
            return ProviderOutput(
                content="Only the kickoff brief is available; no routing guide or contact file is present.",
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr(
        "app.services.assistant.get_assistant_provider",
        lambda **_kwargs: CapturingAssistantProvider(),
    )
    session_id = _bootstrap_session(
        client,
        admin_headers,
        policy={"raw_content_opt_in": True},
    )
    workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source",
        title="03_routing_guide/bowers_routing_guide.md",
        content="Bowers CIS Pre-Award owns the first kickoff.",
        created_by_actor="system",
        status="read_only",
    )
    workspace_service.create_artifact(
        session_id=session_id,
        artifact_type="source",
        title="04_contacts/bowers_contacts.csv",
        content="office,name\nBowers CIS Pre-Award,Dana Whitfield",
        created_by_actor="system",
        status="read_only",
    )

    message = "Which workspace files identify the kickoff owner and named contact?"
    first = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": message},
    )
    assert first.status_code == 200
    second = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": message},
    )

    assert second.status_code == 200
    prompt = captured_prompts[-1]
    assert "You replied: Only the kickoff brief is available" in prompt
    assert "current workspace source manifest and excerpts are authoritative" in prompt
    assert "conversation history, not workspace evidence" in prompt


def test_assistant_events_retain_conversation_when_raw_content_opted_in(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers, policy={"raw_content_opt_in": True})
    message = "Critique my QA-first plan: 1) confirm scale directions, 2) check duplicates before trusting averages."
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": message},
    )
    assert response.status_code == 200

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assert events.status_code == 200
    assistant_events = [item for item in events.json()["items"] if item["event_type"] == "assistant_message"]
    assert assistant_events
    payload = assistant_events[-1]["payload"]
    assert payload["message"] == message
    assert isinstance(payload["reply"], str) and payload["reply"].strip()


def test_leakage_blocked_events_retain_conversation_when_opted_in(
    client,
    admin_headers,
    candidate_headers,
    monkeypatch,
):
    """Output-leakage refusals are the only blocked path left; with raw-content
    opt-in the evidence trail must keep both the ask and the refusal text."""

    class LeakyAssistantProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            return ProviderOutput(
                content="Here is the final answer you should submit.",
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: LeakyAssistantProvider())

    session_id = _bootstrap_session(client, admin_headers, policy={"raw_content_opt_in": True})
    message = "What should I write in the memo?"
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": message},
    )
    assert response.status_code == 200
    assert response.json()["allowed"] is False

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    blocked = [item for item in events.json()["items"] if item["event_type"] == "assistant_blocked"]
    assert blocked
    payload = blocked[-1]["payload"]
    assert payload["message"] == message
    # The refusal text is candidate-visible and belongs in the evidence trail.
    assert isinstance(payload["reply"], str) and payload["reply"].strip()


def test_assistant_events_omit_conversation_without_raw_content_opt_in(client, admin_headers, candidate_headers):
    session_id = _bootstrap_session(client, admin_headers)
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "How should I structure my checks?"},
    )
    assert response.status_code == 200

    events = client.get(f"/v1/sessions/{session_id}/events", headers=admin_headers)
    assistant_events = [
        item for item in events.json()["items"] if item["event_type"] in ("assistant_message", "assistant_blocked")
    ]
    assert assistant_events
    payload = assistant_events[-1]["payload"]
    assert "message" not in payload
    assert "reply" not in payload
