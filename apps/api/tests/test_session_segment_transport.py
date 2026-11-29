import pytest


@pytest.mark.parametrize("repair", [False, True], ids=["initial", "repair"])
def test_segment_provider_uses_strict_structured_output(monkeypatch, repair):
    from app.providers.litellm_provider import LiteLLMProvider
    from app.providers.model_catalog import SUPPORTED_MODEL_IDS
    from app.providers.llm_call_context import EXCLUDED_SIM_LLM_CALL_CONTEXT
    from app.services.session_segments import annotate_messages
    from test_litellm_provider import _base_settings
    _base_settings(monkeypatch)
    calls = []
    transports = []

    def completion(**kwargs):
        calls.append(kwargs)
        content = '{}' if repair and len(calls) == 1 else '{"messages": []}'
        return {"choices": [{"message": {"content": content}}]}

    class Provider(LiteLLMProvider):
        def annotate_segments(self, prompt, **kwargs):
            transports.append(kwargs)
            return super().annotate_segments(prompt, **kwargs)

    provider = Provider(agent_type="evaluator", completion_fn=completion,
                        available_models=set(SUPPORTED_MODEL_IDS))
    assert annotate_messages([], [], provider=provider, context=EXCLUDED_SIM_LLM_CALL_CONTEXT) == []
    assert len(calls) == len(transports) == (2 if repair else 1)
    assert transports[-1] == dict(context=EXCLUDED_SIM_LLM_CALL_CONTEXT,
                                 request_timeout_seconds=480.0, max_retries=0, num_retries=0)
    for call in calls:
        assert call["model"] == "gemini/gemini-4-hydrogen"
        assert call["extra_body"] == {"reasoning_effort": "medium"}
        assert (call['timeout'], call['max_retries'], call['num_retries']) == (480.0, 0, 0)
    wire = calls[0]["response_format"]["json_schema"]
    assert wire["strict"] is True
    assert wire["schema"]["required"] == ["messages"]
    segment = wire["schema"]["$defs"]["SegmentAnnotation"]
    assert "confidence" not in segment["properties"]
    assert set(segment["required"]) == {"span_text", "function", "attributes", "depends_on", "support_verdict"}
