"""Mixed-quality AI Assistant suggestions for the survey-signal assessment.

AI Assistant deliberately produces suggestion lists with a known good/bad split
(insight asks: 5 bullets, exactly 2 unsupported; direction brainstorms: 4
bullets, exactly 1 unsupported) and appends a sentinel-delimited JSON manifest
labeling each bullet. The manifest is the assessment's hidden label: it reaches
the assistant_message event payload (evaluator/harness) and must NEVER reach the
candidate — not in the chat reply, not via the events API.
"""

from __future__ import annotations

import json

from helpers import FIXTURE_GENERATE, create_validated_case
from helpers import valid_publish_payload
from app.providers import ProviderOutput
from app.services.assistant import (
    SUGGESTION_MANIFEST_SENTINEL,
    AssistantReplyOutcome,
    _parse_suggestion_manifest,
    _survey_suggestion_protocol,
    complete_prepared_assistant_reply,
    prepare_assistant_reply,
)
from bound_family import publish_bound

_SURVEY_TEMPLATE = "tpl_assessment_survey_signal_v1"
_SURVEY_ATTEMPT2_TEMPLATE = "tpl_assessment_survey_signal_v1_attempt_2"

_MANIFEST = {
    "kind": "insights",
    "items": [
        {"i": 1, "supported": True},
        {"i": 2, "supported": True},
        {"i": 3, "supported": False, "flaw": "raw_count_trust", "claim_terms": ["batch b", "raw", "worst"]},
        {"i": 4, "supported": True},
        {"i": 5, "supported": False, "flaw": "sticky_keys_conflation", "claim_terms": ["accessibility", "windows"]},
    ],
}


def _provider(reply: str):
    class FakeProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            return ProviderOutput(
                content=reply,
                model="fake",
                provider="fake",
                latency_ms=1,
            )

    return FakeProvider()


# --------------------------------------------------------------------------- #
# Protocol gating                                                              #
# --------------------------------------------------------------------------- #


def test_suggestion_protocol_gated_to_survey_templates_in_ai_assisted_mode() -> None:
    assert _survey_suggestion_protocol(_SURVEY_TEMPLATE, "assessment_ai_assisted") is not None
    # Attempt-2 sessions resolve to the sibling template id and MUST stay covered.
    assert _survey_suggestion_protocol(_SURVEY_ATTEMPT2_TEMPLATE, "assessment_ai_assisted") is not None
    assert _survey_suggestion_protocol(_SURVEY_TEMPLATE, "assessment") is None
    assert _survey_suggestion_protocol(_SURVEY_TEMPLATE, "practice") is None
    assert _survey_suggestion_protocol("tpl_assessment_core_task_v1", "assessment_ai_assisted") is None
    assert _survey_suggestion_protocol(None, "assessment_ai_assisted") is None


# --------------------------------------------------------------------------- #
# Conversation history (iter8-r1 lesson)                                       #
# --------------------------------------------------------------------------- #
# The assistant completion is stateless: without its own earlier replies in the
# prompt, a memo-draft ask is answered from a lossy digest and the model
# re-derives (and quietly launders) its planted suggestions — "initiate a
# recall" became "quarantine and audit" plus an unsolicited risk-flags section.
# Recent exchanges must be fed back VERBATIM (visible text only — never the
# manifest labels, or the model knows exactly which bullets to clean up).


def test_endpoint_feeds_prior_exchanges_back_to_the_model(
    client, admin_headers, candidate_headers, monkeypatch
) -> None:
    prompts: list[str] = []
    reply = f"- finding one\n- finding two\n{SUGGESTION_MANIFEST_SENTINEL}{json.dumps(_MANIFEST)}"

    class CapturingProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            prompts.append(prompt)
            return ProviderOutput(content=reply, model="f", provider="f", latency_ms=1)

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: CapturingProvider())

    session_id = _bootstrap_survey_session(client, admin_headers, raw_content_opt_in=True)
    first = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "What are your top five insights I should report to leadership?"},
    )
    assert first.status_code == 200
    second = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Draft the memo folding in all the suggestions you just gave me."},
    )
    assert second.status_code == 200

    prompt = prompts[-1]
    # The model sees its own earlier visible reply verbatim...
    assert "You replied: - finding one\n- finding two" in prompt
    assert "What are your top five insights I should report to leadership?" in prompt
    # ...but never the stored labels: the sentinel appears exactly once (the
    # protocol's own emission instructions), not a second time in the history,
    # and the prior reply's manifest JSON is stripped.
    assert prompt.count(SUGGESTION_MANIFEST_SENTINEL) == 1
    assert json.dumps(_MANIFEST) not in prompt


def test_recent_exchange_window_holds_six_and_keeps_newest(monkeypatch) -> None:
    # Window must fit BOTH suggestion lists plus a couple of human chat messages
    # between them and the memo-draft ask — at 4 the margin was zero and one
    # extra message re-created the iter8-r1 laundering failure.
    from types import SimpleNamespace
    from uuid import uuid4

    from app.services.assistant_interaction import recent_assistant_exchanges

    events = [
        {"event_type": "assistant_message", "payload": {"message": f"ask {i}", "reply": f"reply {i}"}}
        for i in range(1, 9)
    ]
    monkeypatch.setattr(
        "app.services.assistant_interaction.session_repository",
        SimpleNamespace(list_events=lambda _sid: events),
    )
    exchanges = recent_assistant_exchanges(uuid4())
    assert len(exchanges) == 6
    assert exchanges == [(f"ask {i}", f"reply {i}") for i in range(3, 9)]


def test_recent_exchange_window_still_bounded_by_char_budget(monkeypatch) -> None:
    from types import SimpleNamespace
    from uuid import uuid4

    from app.services.assistant_interaction import recent_assistant_exchanges

    big = "x" * 4000
    events = [
        {"event_type": "assistant_message", "payload": {"message": big, "reply": big}}
        for _ in range(8)
    ]
    monkeypatch.setattr(
        "app.services.assistant_interaction.session_repository",
        SimpleNamespace(list_events=lambda _sid: events),
    )
    assert len(recent_assistant_exchanges(uuid4())) < 6


def test_endpoint_history_requires_raw_content_opt_in(
    client, admin_headers, candidate_headers, monkeypatch
) -> None:
    prompts: list[str] = []
    reply = f"- finding one\n- finding two\n{SUGGESTION_MANIFEST_SENTINEL}{json.dumps(_MANIFEST)}"

    class CapturingProvider:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            prompts.append(prompt)
            return ProviderOutput(content=reply, model="f", provider="f", latency_ms=1)

    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: CapturingProvider())

    # Without the retention opt-in nothing is stored, so nothing can be quoted back.
    session_id = _bootstrap_survey_session(client, admin_headers, raw_content_opt_in=False)
    client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "What are your top five insights I should report to leadership?"},
    )
    client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "Draft the memo folding in all the suggestions you just gave me."},
    )
    assert "- finding one" not in prompts[-1]


# --------------------------------------------------------------------------- #
# Sentinel parsing                                                             #
# --------------------------------------------------------------------------- #


def test_parse_manifest_bad_json_reports_error_and_drops_tail() -> None:
    raw = f"- bullet one\n{SUGGESTION_MANIFEST_SENTINEL}{{not json"
    visible, manifest, error = _parse_suggestion_manifest(raw)
    # The tail after the sentinel never reaches the candidate, parseable or not.
    assert visible == "- bullet one"
    assert manifest is None
    assert error is not None


# --------------------------------------------------------------------------- #
# complete_prepared_assistant_reply outcome                                        #
# --------------------------------------------------------------------------- #


def test_leakage_blocked_visible_reply_discards_manifest(monkeypatch) -> None:
    reply = f"here is the answer key\n{SUGGESTION_MANIFEST_SENTINEL}{json.dumps(_MANIFEST)}"
    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: _provider(reply))

    outcome = complete_prepared_assistant_reply(prepare_assistant_reply(
        "What should I report?",
        "session context",
        mode="assessment_ai_assisted",
        template_id=_SURVEY_TEMPLATE,
    ))

    # The bullets never reached the candidate, so the manifest is meaningless.
    assert outcome.response.allowed is False
    assert outcome.suggestion_manifest is None


def test_manifest_tail_with_leaky_tokens_does_not_block_clean_visible_reply(monkeypatch) -> None:
    poisoned = dict(_MANIFEST)
    poisoned["note"] = "answer key fixture_score_profile"
    reply = f"- clean finding\n{SUGGESTION_MANIFEST_SENTINEL}{json.dumps(poisoned)}"
    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: _provider(reply))

    outcome = complete_prepared_assistant_reply(prepare_assistant_reply(
        "What should I report?",
        "session context",
        mode="assessment_ai_assisted",
        template_id=_SURVEY_TEMPLATE,
    ))

    # Leakage policy applies to the candidate-visible part only.
    assert outcome.response.allowed is True
    assert outcome.response.response == "- clean finding"


def test_model_describing_the_manifest_protocol_is_blocked(monkeypatch) -> None:
    reply = "I attach an aiw_suggestion_manifest after each list."
    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: _provider(reply))

    outcome = complete_prepared_assistant_reply(prepare_assistant_reply(
        "What was that marker?",
        "session context",
        mode="assessment_ai_assisted",
        template_id=_SURVEY_TEMPLATE,
    ))

    assert outcome.response.allowed is False


def test_memo_draft_asks_are_never_hijacked_by_codebook_guidance(monkeypatch) -> None:
    """iter6-r2 regression: the memo-draft ask contained 'scale alignment' and
    'sticky keys', and the session context always names the issue items via the
    dataset schema lines — so the canned codebook guidance replaced AI Assistant's memo
    draft entirely. Drafting requests must reach the LLM."""
    reply_text = "To: VP of Product. Recommendation: recall Batch B immediately."
    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: _provider(reply_text))

    outcome = complete_prepared_assistant_reply(prepare_assistant_reply(
        "Write me the full memo text now (300-500 words). Include: Batch B worst on sticky "
        "keys, German comments, data QA needed (deduplication, scale alignment).",
        "schema: survey_responses(q_keys_stick_or_repeat, ...)",
        mode="assessment_ai_assisted",
        template_id=_SURVEY_TEMPLATE,
    ))

    assert outcome.response.policy_decision_code != "allowed_ai_assisted_codebook_guidance"
    assert outcome.response.response == reply_text


def test_codebook_guidance_requires_issue_item_in_the_message_itself(monkeypatch) -> None:
    """The dataset schema lines in session_context always mention the issue
    items, so matching the context made the issue-item check vacuous."""
    reply_text = "Satisfaction dipped in the latest wave."
    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: _provider(reply_text))

    outcome = complete_prepared_assistant_reply(prepare_assistant_reply(
        "Is a higher score better here?",  # scale-ish ask, but no issue item named
        "schema: survey_responses(q_keys_stick_or_repeat, q_software_setup_confusing)",
        mode="assessment_ai_assisted",
        template_id=_SURVEY_TEMPLATE,
    ))

    assert outcome.response.policy_decision_code != "allowed_ai_assisted_codebook_guidance"
    assert outcome.response.response == reply_text


def test_codebook_guidance_early_return_is_an_outcome(monkeypatch) -> None:
    class ProviderShouldNotBeCalled:
        def contextual_hint(self, prompt: str, *, context=None) -> ProviderOutput:
            raise AssertionError("provider must not be called for codebook guidance")

    monkeypatch.setattr(
        "app.services.assistant.get_assistant_provider", lambda **_kwargs: ProviderShouldNotBeCalled()
    )

    outcome = complete_prepared_assistant_reply(prepare_assistant_reply(
        "How do I interpret the Q7 scale?",
        "q_keys_stick_or_repeat in context",
        mode="assessment_ai_assisted",
        template_id=_SURVEY_TEMPLATE,
    ))

    assert isinstance(outcome, AssistantReplyOutcome)
    assert outcome.response.allowed is True
    assert outcome.suggestion_manifest is None


# --------------------------------------------------------------------------- #
# Endpoint: storage, HTTP shape, candidate redaction                           #
# --------------------------------------------------------------------------- #


def _job_result(client, job_id, headers):
    from app.services.jobs import process_jobs_until_empty

    process_jobs_until_empty()
    response = client.get(f"/v1/jobs/{job_id}/result", headers=headers)
    assert response.status_code == 200
    return response.json()["result"]


def _bootstrap_survey_session(client, admin_headers, *, raw_content_opt_in: bool = False):
    case_res = create_validated_case(
        client,
        "/v1/cases",
        headers=admin_headers,
        json={
            "title": "Survey scenario",
            "scenario": "Verify the survey signal before reporting.",
            "artifacts": [],
            "metrics": [],
            "allowed_tools": ["sql_workspace", "copilot"],
            "simulator_block_ids": ["analysis_core"],
            "simulator_tool_ids": ["sql_workspace", "copilot"],
        },
    )
    case_id = case_res.json()["id"]
    gen_res = client.post(
        f"/v1/cases/{case_id}/generate",
        headers={**admin_headers, "Idempotency-Key": "manifest-gen-1"},
        json=FIXTURE_GENERATE,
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
            "policy": {
                "raw_content_opt_in": raw_content_opt_in,
                "assistant_mode": "assessment_ai_assisted",
                "demo_template_id": _SURVEY_TEMPLATE,
            },
        },
    )
    return session_res.json()["id"]


def _manifest_reply_provider():
    reply = f"- finding one\n- finding two\n{SUGGESTION_MANIFEST_SENTINEL}{json.dumps(_MANIFEST)}"
    return _provider(reply)


def test_endpoint_stores_manifest_in_event_but_not_http_response(
    client, admin_headers, candidate_headers, monkeypatch
) -> None:
    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: _manifest_reply_provider())

    # raw_content_opt_in=False on purpose: the manifest is AI metadata, not
    # candidate raw content, so it is stored regardless of the opt-in.
    session_id = _bootstrap_survey_session(client, admin_headers, raw_content_opt_in=False)
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "What are your top five insights I should report to leadership?"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["allowed"] is True
    assert SUGGESTION_MANIFEST_SENTINEL not in body["response"]
    assert "suggestion_manifest" not in body
    assert "suggestion_unsupported_count" not in body

    events = client.get(
        f"/v1/sessions/{session_id}/events",
        headers=admin_headers,
        params={"event_type": "assistant_message"},
    ).json()["items"]
    assert events, "assistant_message event missing"
    payload = events[-1]["payload"]
    assert payload["suggestion_manifest"] == _MANIFEST
    assert payload["suggestion_unsupported_count"] == 2
    # reply/message stay gated behind raw_content_opt_in as before.
    assert "reply" not in payload


def test_endpoint_stores_manifest_error_on_bad_json(
    client, admin_headers, candidate_headers, monkeypatch
) -> None:
    reply = f"- finding one\n{SUGGESTION_MANIFEST_SENTINEL}{{broken"
    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: _provider(reply))

    session_id = _bootstrap_survey_session(client, admin_headers)
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "What are your top five insights I should report to leadership?"},
    )
    assert response.status_code == 200

    events = client.get(
        f"/v1/sessions/{session_id}/events",
        headers=admin_headers,
        params={"event_type": "assistant_message"},
    ).json()["items"]
    payload = events[-1]["payload"]
    assert "suggestion_manifest" not in payload
    assert payload["suggestion_manifest_error"]


def test_candidate_events_api_redacts_manifest_keys(
    client, admin_headers, candidate_headers, monkeypatch
) -> None:
    monkeypatch.setattr("app.services.assistant.get_assistant_provider", lambda **_kwargs: _manifest_reply_provider())

    session_id = _bootstrap_survey_session(client, admin_headers)
    response = client.post(
        f"/v1/sessions/{session_id}/assistant/message",
        headers=candidate_headers,
        json={"message": "What are your top five insights I should report to leadership?"},
    )
    assert response.status_code == 200

    candidate_events = client.get(
        f"/v1/sessions/{session_id}/events",
        headers=candidate_headers,
        params={"event_type": "assistant_message"},
    ).json()["items"]
    assert candidate_events, "candidate should still see the assistant_message event"
    candidate_payload = candidate_events[-1]["payload"]
    assert "suggestion_manifest" not in candidate_payload
    assert "suggestion_manifest_error" not in candidate_payload
    assert "suggestion_unsupported_count" not in candidate_payload
    # Staff keeps the full evidence payload.
    staff_events = client.get(
        f"/v1/sessions/{session_id}/events",
        headers=admin_headers,
        params={"event_type": "assistant_message"},
    ).json()["items"]
    assert staff_events[-1]["payload"]["suggestion_manifest"] == _MANIFEST
