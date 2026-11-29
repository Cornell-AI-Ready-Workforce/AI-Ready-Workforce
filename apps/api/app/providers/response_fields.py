"""Read fields, usage and completion metadata from provider response dictionaries or SDK objects."""

from typing import Any


def field(value: Any, name: str) -> Any:
    return value.get(name) if isinstance(value, dict) else getattr(value, name, None)


def mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if hasattr(value, "model_dump"):
        dumped = value.model_dump()
        return dumped if isinstance(dumped, dict) else {}
    return {}


def response_model_id(response: Any) -> str | None:
    model = field(response, "model")
    if not isinstance(model, str):
        return None
    stripped = model.strip()
    return stripped or None


def usage_field(response: Any, field_name: str, *, details: str | None = None) -> int | None:
    usage = response.get("usage") if isinstance(response, dict) else getattr(response, "usage", None)
    if details is not None:
        usage = field(usage, details)
    if usage is None:
        return None
    value = usage.get(field_name) if isinstance(usage, dict) else getattr(usage, field_name, None)
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def response_finish_reason(response: Any) -> str | None:
    choices = field(response, "choices")
    if not isinstance(choices, list) or not choices:
        return None
    value = field(choices[0], "finish_reason")
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    return normalized or None
