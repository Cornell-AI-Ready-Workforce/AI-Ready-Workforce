"""Workspace-turn request messages and tool wire for the LiteLLM provider.

Moved out of litellm_provider.py unchanged so that file stays within its size baseline (L530).
"""

from __future__ import annotations

import json
from typing import Any

from app.providers.contracts import AssistantToolDefinition, AssistantToolExchange


ASSISTANT_CONTINUE_INSTRUCTION = (
    "Continue exactly where you stopped. Do not repeat any text already provided."
)


def _workspace_tool_wire(definition: AssistantToolDefinition) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": definition.name,
            "description": definition.description,
            "parameters": definition.parameters,
        },
    }


def _workspace_messages(
    prompt: str,
    tool_history: tuple[AssistantToolExchange, ...],
    continuation_from: str | None = None,
    system_message: str | None = None,
) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
    if system_message is not None:
        messages.insert(0, {"role": "system", "content": system_message})
    for exchange in tool_history:
        messages.extend(
            [
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": exchange.tool_call_id,
                            "type": "function",
                            "function": {
                                "name": exchange.tool_name,
                                "arguments": json.dumps(
                                    exchange.arguments,
                                    ensure_ascii=False,
                                    sort_keys=True,
                                ),
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": exchange.tool_call_id,
                    "name": exchange.tool_name,
                    "content": json.dumps(
                        exchange.output,
                        ensure_ascii=False,
                        sort_keys=True,
                        default=str,
                    ),
                },
            ]
        )
    if continuation_from is not None:
        messages.extend(
            [
                {"role": "assistant", "content": continuation_from},
                {"role": "user", "content": ASSISTANT_CONTINUE_INSTRUCTION},
            ]
        )
    return messages
