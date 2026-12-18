"""Read provider responses for call records and application output."""

import json
import logging
from typing import Any

from app.providers.response_fields import field, response_finish_reason


_llm_logger = logging.getLogger("aiw.llm")


def _raw_response_body_text(response: Any) -> str:
    if isinstance(response, str):
        return response
    if isinstance(response, bytes):
        return response.decode("utf-8", errors="replace")
    if hasattr(response, "model_dump_json"):
        return str(response.model_dump_json())
    if hasattr(response, "model_dump"):
        return json.dumps(response.model_dump(), sort_keys=True, default=str)
    return json.dumps(response, sort_keys=True, default=str)


def _extract_text(response: Any, *, preserve_whitespace: bool = False) -> str:
    def resolved_text(value: str) -> str:
        return value if preserve_whitespace else value.strip()

    if isinstance(response, dict):
        choices = response.get("choices")
        if isinstance(choices, list) and choices:
            first = choices[0] if isinstance(choices[0], dict) else {}
            message = first.get("message") if isinstance(first, dict) else None
            if isinstance(message, dict):
                content = message.get("content")
                if isinstance(content, str) and content.strip():
                    return resolved_text(content)
                if isinstance(content, list):
                    text_parts: list[str] = []
                    for item in content:
                        if not isinstance(item, dict):
                            continue
                        text = item.get("text")
                        if isinstance(text, str) and text.strip():
                            text_parts.append(text.strip())
                    if text_parts:
                        return "\n".join(text_parts)

        output_text = response.get("output_text")
        if isinstance(output_text, str) and output_text.strip():
            return resolved_text(output_text)
    else:
        choices = getattr(response, "choices", None)
        if isinstance(choices, list) and choices:
            first = choices[0]
            message = getattr(first, "message", None)
            if message is not None:
                content = getattr(message, "content", None)
                if isinstance(content, str) and content.strip():
                    return resolved_text(content)
        output_text = getattr(response, "output_text", None)
        if isinstance(output_text, str) and output_text.strip():
            return resolved_text(output_text)

    raise RuntimeError("provider_litellm_empty_response")


def _response_message(response: Any) -> Any:
    choices = response.get("choices") if isinstance(response, dict) else getattr(response, "choices", None)
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("provider_litellm_workspace_response_invalid")
    first = choices[0]
    return first.get("message") if isinstance(first, dict) else getattr(first, "message", None)


def _extract_workspace_turn_wire(
    response: Any,
    *,
    allowed_tool_names: frozenset[str],
    preserve_text_whitespace: bool = False,
) -> str:
    message = _response_message(response)
    if message is None:
        raise RuntimeError("provider_litellm_workspace_response_invalid")
    tool_calls = field(message, "tool_calls")
    if tool_calls:
        if not isinstance(tool_calls, list):
            raise RuntimeError("provider_litellm_workspace_tool_count_invalid")
        if len(tool_calls) > 1:
            # A name outside the registry can contain arbitrary model output.
            names = (field(field(call, "function"), "name") for call in tool_calls[1:])
            _llm_logger.warning(json.dumps({
                "event": "workspace_turn_extra_tool_calls_dropped",
                "dropped_count": len(tool_calls) - 1,
                "tool_names": [
                    name if isinstance(name, str) and name in allowed_tool_names else "unknown" for name in names
                ],
            }))
        tool_call = tool_calls[0]
        tool_call_id = str(field(tool_call, "id") or "").strip()
        function = field(tool_call, "function")
        tool_name = str(field(function, "name") or "").strip()
        raw_arguments = field(function, "arguments")
        if not tool_call_id or tool_name not in allowed_tool_names:
            raise RuntimeError("provider_litellm_workspace_tool_invalid")
        if isinstance(raw_arguments, str):
            try:
                arguments = json.loads(raw_arguments)
            except json.JSONDecodeError as exc:
                raise RuntimeError("provider_litellm_workspace_arguments_invalid") from exc
        else:
            arguments = raw_arguments
        if not isinstance(arguments, dict):
            raise RuntimeError("provider_litellm_workspace_arguments_invalid")
        raw_text = field(message, "content")
        text = raw_text.strip() if isinstance(raw_text, str) else None
        return json.dumps(
            {
                "kind": "tool_call",
                "tool_name": tool_name,
                "arguments": arguments,
                "tool_call_id": tool_call_id,
                "text": text or None,
            },
            sort_keys=True,
        )
    content = _extract_text(
        response,
        preserve_whitespace=preserve_text_whitespace or response_finish_reason(response) == "length",
    )
    return json.dumps(
        {
            "kind": "assistant_message",
            "content": content if preserve_text_whitespace else content.lstrip(),
        },
        sort_keys=True,
    )
