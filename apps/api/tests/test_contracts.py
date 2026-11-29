import pytest
from pydantic import TypeAdapter, ValidationError

from app.schemas.contracts import (
    CandidateSummaryStripReady,
    DimensionScoreOutput,
)
from app.schemas.intake import (
    IntakeDraftTaskFamilyRequest,
)
from app.schemas.workspace import DeckOperation


@pytest.mark.parametrize(('op', 'field'), [
    ({'kind': 'set_text', 'id': 'a', 'html': '', 'expected_text': ''}, 'id'),
    ({'kind': 'set_font', 'id': 'a', 'family': None}, 'id'),
    ({'kind': 'delete_element', 'id': 'a'}, 'id'),
    ({'kind': 'insert_sibling', 'after_id': 'a', 'new_id': 'b', 'html': ''}, 'after_id'),
    ({'kind': 'insert_sibling', 'after_id': 'a', 'new_id': 'b', 'html': ''}, 'new_id'),
])
def test_deck_operation_id_bounds(op, field):
    adapter = TypeAdapter(DeckOperation)
    adapter.validate_python({**op, field: 'a' * 64})
    for invalid in ('a' * 65, 'Bad ID', '', '-first'):
        with pytest.raises(ValidationError):
            adapter.validate_python({**op, field: invalid})


@pytest.mark.parametrize(('op', 'field'), [
    ({'kind': 'set_text', 'id': 'a', 'html': '', 'expected_text': ''}, 'html'),
    ({'kind': 'set_text', 'id': 'a', 'html': '', 'expected_text': ''}, 'expected_text'),
    ({'kind': 'insert_sibling', 'after_id': 'a', 'new_id': 'b', 'html': ''}, 'html'),
])
def test_deck_operation_text_bounds(op, field):
    adapter = TypeAdapter(DeckOperation)
    adapter.validate_python({**op, field: 'é' * 32768})
    with pytest.raises(ValidationError):
        adapter.validate_python({**op, field: 'é' * 32769})

@pytest.mark.parametrize("release_tag", [None, "", "v0.8.1"])
def test_meta_version_includes_release_tag(client, monkeypatch, release_tag):
    from app.core.config import get_settings

    monkeypatch.delenv("AIW_RELEASE_TAG", raising=False)
    if release_tag is not None:
        monkeypatch.setenv("AIW_RELEASE_TAG", release_tag)
    get_settings.cache_clear()
    try:
        response = client.get("/v1/meta/version")
        assert response.status_code == 200
        settings = get_settings()
        assert response.json() == {
            "api_version": settings.api_version,
            "schema_version": settings.schema_version,
            "git_sha": settings.git_sha,
            "release_tag": release_tag,
        }
    finally:
        get_settings.cache_clear()


def test_openapi_task_family_has_no_scoring_config_contract(client):
    components = client.get("/openapi.json").json()["components"]["schemas"]

    assert "ScoringConfig" not in components
    assert "scoring_config" not in components["TaskFamily"]["properties"]


def test_openapi_candidate_workspace_deliverable_progress_has_no_readiness(client):
    schema = client.get("/openapi.json").json()
    progress = schema["components"]["schemas"][
        "CandidateWorkspaceDeliverableProgress"
    ]

    assert "readiness" not in progress["properties"]
    assert "readiness" not in progress["required"]


def test_openapi_generate_and_staff_score_payloads_are_explicit(client):
    schema = client.get("/openapi.json").json()
    components = schema["components"]["schemas"]

    def resolve_properties(node: dict) -> dict:
        if "$ref" in node:
            ref = str(node["$ref"]).split("/")[-1]
            return resolve_properties(components[ref])
        for keyword in ("allOf", "anyOf", "oneOf"):
            if keyword in node:
                for child in node[keyword]:
                    props = resolve_properties(child)
                    if props:
                        return props
        return node.get("properties", {})

    generate_post = schema["paths"]["/v1/cases/{case_id}/generate"]["post"]
    assert "requestBody" in generate_post
    generate_schema = generate_post["requestBody"]["content"]["application/json"]["schema"]
    generate_properties = resolve_properties(generate_schema)
    assert "mode" in generate_properties
    assert "template_id" in generate_properties
    assert "variant_count" in generate_properties
    assert "model_override" in generate_properties
    assert "reasoning_effort" in generate_properties
    assert "thinking_budget_tokens" in generate_properties

    # L539: no staff score request mode is left for the only scorer, so the endpoint is gone.
    assert "/v1/sessions/{session_id}/score" not in schema["paths"]
    assert "SessionScoreRequest" not in components
    # L540 removed Practice.
    assert not [path for path in schema["paths"] if path.startswith("/v1/practice")]
    assert not [name for name in components if name.startswith("Practice")]

    assistant_post = schema["paths"]["/v1/sessions/{session_id}/assistant/message"]["post"]
    assert "requestBody" in assistant_post
    assistant_schema = assistant_post["requestBody"]["content"]["application/json"]["schema"]
    assistant_properties = resolve_properties(assistant_schema)
    assert "model_override" in assistant_properties
    assert "reasoning_effort" in assistant_properties
    assert "thinking_budget_tokens" in assistant_properties


def test_intake_draft_allows_one_authored_variant_but_not_one_model_variant():
    authored = IntakeDraftTaskFamilyRequest.model_validate(
        {
            "variant_count": 1,
            "generation_mode": "authored",
            "authored_content": {},
        }
    )

    assert authored.variant_count == 1

    with pytest.raises(
        ValidationError,
        match="model generation variant_count must be from 5 to 20",
    ):
        IntakeDraftTaskFamilyRequest.model_validate(
            {
                "variant_count": 1,
                "generation_mode": "model",
            }
        )


def test_candidate_summary_allows_45_words_within_320_characters():
    where_to_grow = "verify " * 44 + "results"

    assert len(where_to_grow.split()) == 45
    assert 240 < len(where_to_grow) <= 320
    summary = CandidateSummaryStripReady(
        strengths="Clear synthesis.",
        where_to_grow=where_to_grow,
        practice_this_month="Verify results.",
    )

    assert summary.where_to_grow == where_to_grow


def test_openapi_report_summary_extensions_exist(client):
    schema = client.get("/openapi.json").json()
    components = schema["components"]["schemas"]

    report_summary = components["ReportSummary"]["properties"]
    assert "has_human_review" in report_summary
    assert "final_score_source" in report_summary
    assert "confidence" not in report_summary
    assert "final_confidence" not in report_summary
    assert "decision_support" not in report_summary
    assert "score_diagnostics" in report_summary

    public_score_result = components["PublicScoreResult"]["properties"]
    assert "confidence" not in public_score_result
    public_dimension_score = components["PublicDimensionScoreOutput"]["properties"]
    assert "confidence" not in public_dimension_score
    assert "candidate_strength" in public_dimension_score
    dimension_score = DimensionScoreOutput.model_json_schema()["properties"]
    assert "candidate_strength" in dimension_score
    assert "strength_action_id" in dimension_score
    assert "strength_action_id" not in public_dimension_score
    assert "ActionLedgerEntry" not in components

    rubric_dimension = components["RubricDimension"]["properties"]
    assert "weight" in rubric_dimension

    oral_response = components["OralResponse"]["properties"]
    assert "clip_type" in oral_response
    assert "duration_ms" in oral_response
    assert "mime_type" in oral_response
    assert "transcript_text" in oral_response
    assert "transcription_model" in oral_response
    assert "audio_retained" in oral_response

    assessment_debrief = components["AssessmentDebrief"]["properties"]
    assert "fluency_sections" in assessment_debrief
    assert "overall_score" in assessment_debrief
    summary_strip = assessment_debrief["summary_strip"]
    assert summary_strip["anyOf"][0]["discriminator"]["propertyName"] == "status"
    assert {
        item["$ref"].rsplit("/", 1)[-1]
        for item in summary_strip["anyOf"][0]["oneOf"]
    } == {
        "CandidateSummaryStripGenerating",
        "CandidateSummaryStripReady",
        "CandidateSummaryStripFailed",
    }
    ready_summary = components["CandidateSummaryStripReady"]["properties"]
    assert {"status", "strengths", "where_to_grow", "practice_this_month"} <= set(
        ready_summary
    )
    failed_summary = components["CandidateSummaryStripFailed"]["properties"]
    assert {"status", "error_code", "error_detail"} <= set(failed_summary)
    for dropped in (
        "summary",
        "summary_bullets",
        "strengths",
        "focus_areas",
        "next_drills",
        "ai_readiness_practices",
        "evidence_fragments",
        "event_coverage",
        "expected_event_groups",
        "missing_event_groups",
        # PI redesign 2026-06-15: removed from the candidate payload.
        "attempt_comparison",
        "ai_collaboration_feedback",
        "readiness_label",
        "claim_boundary",
    ):
        assert dropped not in assessment_debrief
    section = components["FluencyDimensionSection"]["properties"]
    for field in (
        "key",
        "label",
        "definition",
        "subtitle",
        "score",
        "prior_attempt_score",
    ):
        assert field in section
    assert {"what_you_did_well", "ways_to_improve", "highlights"}.isdisjoint(section)
    assert "prior_attempt_score" not in components["FluencyDimensionSection"]["required"]
    adaptive = components["AdaptiveFlexibilityV3"]["properties"]
    assert set(adaptive) == {"status", "failure_code", "af_line", "level", "level_label", "level_status", "explanation", "definition", "subtitle", "steps", "steps_line"}
    assert {"definition", "subtitle"} <= set(components["AdaptiveFlexibilityV3"]["required"])
    assert adaptive["definition"]["type"] == adaptive["subtitle"]["type"] == "string"
    assert adaptive["level"]["anyOf"][0]["enum"] == ["minimal", "moderate", "strong"]
    assert adaptive["level_status"]["anyOf"] == [
        {"enum": ["generating", "ready", "failed", "not_applicable"], "type": "string"}, {"type": "null"}]
    assert adaptive["steps"]["anyOf"] == [
        {"items": {"$ref": "#/components/schemas/AdaptiveStep"}, "type": "array"}, {"type": "null"}]
    assert set(components["AdaptiveStep"]["required"]) == set(components["AdaptiveStep"]["properties"]) == {"step_id", "name"}
    assert adaptive["steps_line"]["anyOf"] == [{"type": "string"}, {"type": "null"}]


@pytest.mark.parametrize(
    "payload",
    [
        {"status": "observed", "key": "diligence", "rationale": "Observed."},
        {
            "status": "observed",
            "key": "diligence",
            "score": 0.8,
            "rationale": "Observed.",
            "opportunity_status": "required_evidence_missing",
            "not_observed_reason": "Missing evidence.",
        },
        {
            "status": "not_observed",
            "key": "diligence",
            "score": 0.0,
            "rationale": "Not observed.",
            "opportunity_status": "required_evidence_missing",
            "not_observed_reason": "Missing evidence.",
        },
        {
            "status": "not_observed",
            "key": "diligence",
            "rationale": "Not observed.",
            "opportunity_status": "required_evidence_missing",
        },
    ],
)
def test_dimension_score_observation_states_reject_contradictory_payloads(payload):
    with pytest.raises(ValueError):
        DimensionScoreOutput.model_validate(payload)


def test_chat_openapi_addendum_contract():
    from app.main import app
    schema = app.openapi()
    assert "/v1/sessions/{session_id}/feedback-chat" in schema["paths"]
    models = schema["components"]["schemas"]
    message = models["FeedbackChatMessage"]["properties"]
    assert message["role"]["enum"] == ["candidate", "assistant"]
    assert message["status"]["enum"] == ["pending", "delivered", "failed"]
    assert "202" in schema["paths"]["/v1/sessions/{session_id}/feedback-chat/messages"]["post"]["responses"]
    assert models["FeedbackChatRequest"]["properties"]["text"]["maxLength"] == 8000
    assert "quoted_spans" in message
