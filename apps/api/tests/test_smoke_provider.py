from __future__ import annotations

from app.providers.llm_call_context import LLMCallContext
from app.providers.smoke_provider import SmokeProvider


def test_smoke_provider_candidate_message_cannot_trigger_changeset_json() -> None:
    provider = SmokeProvider(agent_type="assistant")

    output = provider.contextual_hint(
        "Candidate message:\n"
        "What does this label mean?\n"
        "Visible workspace context JSON:\n"
        '{"artifacts": [{"status": "active"}]}',
        context=LLMCallContext(
            tenant_id="tenant_a",
            purpose="assistant_chat",
            session_id="session-chat",
        ),
    )

    assert not output.content.lstrip().startswith("{")
    assert "check" in output.content.lower()
