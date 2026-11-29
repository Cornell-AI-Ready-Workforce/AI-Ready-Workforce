import pytest
from litellm.utils import get_bundled_model_cost_map

from app.core.config import get_settings
from app.providers.contracts import AssistantToolDefinition
from app.providers.litellm_provider import LiteLLMProvider
from app.providers.llm_call_context import EXCLUDED_SIM_LLM_CALL_CONTEXT
from app.providers.model_catalog import SUPPORTED_MODEL_IDS


@pytest.fixture
def recorded_provider():
    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        return {"choices": [{"finish_reason": "stop", "message": {"content": "ok"}}]}

    def build(model):
        route = f"proxy.{model}"
        return LiteLLMProvider(
            agent_type="assistant",
            model_override=model,
            available_models={route},
            resolved_models_by_supported={model: route},
            completion_fn=completion,
        )

    return build, calls


@pytest.mark.parametrize(
    ("model", "budget", "expected"),
    [
        ("gemini/gemini-3.8-flash", None, 65536),
        ("chatgpt/gpt-5.2", None, 64000),
        ("gemini/gemini-3.5-transcribe", None, 32768),
        ("anthropic/claude-opus-4-6", None, 65536),
    ] + [(model, 100, 100) for model in SUPPORTED_MODEL_IDS],
)
def test_workspace_requests_respect_setting_and_model_limit(
    recorded_provider, monkeypatch, model, expected, budget
):
    if budget is not None:
        monkeypatch.setattr(get_settings(), "assistant_max_output_tokens", budget)
    build, calls = recorded_provider
    provider = build(model)
    tools = (AssistantToolDefinition(name="read", description="", parameters={"type": "object"}),)

    first = provider.workspace_turn("", tools=tools, context=EXCLUDED_SIM_LLM_CALL_CONTEXT)
    provider.workspace_turn(
        "", tools=tools, continuation_from=first.content, context=EXCLUDED_SIM_LLM_CALL_CONTEXT
    )

    assert [call["max_tokens"] for call in calls] == [expected] * 2
    assert all(call["model"] == f"proxy.{model}" for call in calls)


@pytest.mark.parametrize("entry", [{}, {"max_output_tokens": None, "max_tokens": 1}])
def test_workspace_without_output_limit_keeps_setting(recorded_provider, monkeypatch, entry):
    model = "gemini/gemini-3.8-flash"
    monkeypatch.setitem(get_bundled_model_cost_map(), model, entry)
    build, calls = recorded_provider
    provider = build(model)

    provider.workspace_turn(
        "",
        tools=(AssistantToolDefinition(name="read", description="", parameters={"type": "object"}),),
        context=EXCLUDED_SIM_LLM_CALL_CONTEXT,
    )

    assert calls[0]["max_tokens"] == 65536


def test_workspace_setting_does_not_add_a_hint_limit(recorded_provider, monkeypatch):
    monkeypatch.setattr(get_settings(), "assistant_max_output_tokens", 100)
    build, calls = recorded_provider
    provider = build("chatgpt/gpt-5.2")

    provider.contextual_hint("", context=EXCLUDED_SIM_LLM_CALL_CONTEXT)

    assert "max_tokens" not in calls[0]
