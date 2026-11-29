from __future__ import annotations

import json
import re
import ssl
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable, Literal, Protocol
from urllib import error as urllib_error
from urllib import request as urllib_request

import certifi

from app.core.config import get_settings
from app.schemas.common import ModelOptionStatus, ModelOptionsResponse


MutationStyle = Literal["patch", "edit_write"]
TRANSCRIPTION_MODEL_ID = "gemini/gemini-3.5-transcribe"


@dataclass(frozen=True, slots=True)
class ModelCapabilities:
    supports_reasoning_effort: bool
    supports_thinking_budget: bool
    xhigh_allowed: bool
    mutation_style: MutationStyle
    supports_temperature: bool = True


SUPPORTED_MODEL_IDS: tuple[str, ...] = (
    "gpt-5.3-codex",
    "chatgpt/gpt-5.2",
    "gemini/gemini-3.1-pro-preview",
    "gemini/gemini-3.1-flash-lite",
    TRANSCRIPTION_MODEL_ID,
    "gemini/gemini-3.7-flash",
    "gemini/gemini-3.8-flash",
    "gemini/gemini-4-argon",
    "gemini/gemini-4-hydrogen",
    "gemini/gemini-4-neon",
    "anthropic/claude-opus-4-6",
)

DEFAULT_MODEL_BY_AGENT: dict[str, str] = {
    "codesign": "gemini/gemini-4-neon",
    "assistant": "gemini/gemini-4-hydrogen",
    "evaluator": "gemini/gemini-4-hydrogen",
    "feedback_chat": "gemini/gemini-4-hydrogen",
}

GEMINI_4_ARGON_ROUTE = "nto.gemini-4-argon"
GEMINI_4_HYDROGEN_ROUTE = "nto.gemini-4-hydrogen"

MODEL_CAPABILITIES: dict[str, ModelCapabilities] = {
    "gpt-5.3-codex": ModelCapabilities(True, False, True, "patch"),
    "chatgpt/gpt-5.2": ModelCapabilities(True, False, True, "patch"),
    "gemini/gemini-3.1-pro-preview": ModelCapabilities(False, False, False, "edit_write"),
    "gemini/gemini-3.1-flash-lite": ModelCapabilities(False, False, False, "edit_write"),
    TRANSCRIPTION_MODEL_ID: ModelCapabilities(False, False, False, "edit_write"),
    "gemini/gemini-3.7-flash": ModelCapabilities(True, False, False, "edit_write", supports_temperature=False),
    "gemini/gemini-3.8-flash": ModelCapabilities(True, False, False, "edit_write", supports_temperature=False),
    "gemini/gemini-4-argon": ModelCapabilities(True, False, False, "edit_write", supports_temperature=False),
    "gemini/gemini-4-hydrogen": ModelCapabilities(True, False, False, "edit_write", supports_temperature=False),
    "gemini/gemini-4-neon": ModelCapabilities(True, False, False, "edit_write", supports_temperature=False),
    "anthropic/claude-opus-4-6": ModelCapabilities(False, True, False, "edit_write"),
}

_MODEL_SETTING_BY_AGENT: dict[str, str] = {
    "codesign": "model_codesign",
    "assistant": "model_assistant",
    "evaluator": "model_evaluator",
    "feedback_chat": "model_feedback_chat",
}


def default_model_for_agent(agent_type: str) -> str:
    setting_name = _MODEL_SETTING_BY_AGENT[agent_type]
    configured = getattr(get_settings(), setting_name)
    return configured.strip() if configured and configured.strip() else DEFAULT_MODEL_BY_AGENT[agent_type]


def default_models_by_agent() -> dict[str, str]:
    return {agent_type: default_model_for_agent(agent_type) for agent_type in DEFAULT_MODEL_BY_AGENT}


def required_model_ids() -> tuple[str, ...]:
    return tuple(dict.fromkeys(default_models_by_agent().values()))

MODEL_ID_ALIASES: dict[str, tuple[str, ...]] = {
    "gpt-5.3-codex": (
        "gpt-5.3-codex",
        "openai.gpt-5.3-codex",
        "openai/gpt-5.3-codex",
        "azure/gpt-5.3-codex",
        "azure_ai/gpt-5.3-codex",
    ),
    "chatgpt/gpt-5.2": (
        "chatgpt/gpt-5.2",
        "openai.gpt-5.2",
        "openai.gpt-5.2-chat",
        "openai.gpt-5.2.2025-12-11",
        "openai.gpt-5.2-chat.2025-12-11",
        "azure/gpt-5.2",
        "azure/gpt-5.2-chat",
        "openai/gpt-5.2",
        "openai/gpt-5.2-chat",
    ),
    "gemini/gemini-3.1-pro-preview": (
        "gemini/gemini-3.1-pro-preview",
        "google.gemini-3.1-pro-preview",
        "vertex_ai/gemini-3.1-pro-preview",
        "google/gemini-3.1-pro-preview",
        "nto.google.gemini-3.1-pro-preview",
    ),
    "gemini/gemini-3.1-flash-lite": (
        "gemini/gemini-3.1-flash-lite",
        "gemini-3.1-flash-lite",
        "google.gemini-3.1-flash-lite",
        "vertex_ai/gemini-3.1-flash-lite",
        "google/gemini-3.1-flash-lite",
        "nto.gemini-3.1-flash-lite",
    ),
    TRANSCRIPTION_MODEL_ID: (
        TRANSCRIPTION_MODEL_ID,
        "nto.gemini-3.5-transcribe",
        "gemini-3.5-transcribe",
        "google.gemini-3.5-transcribe",
        "vertex_ai/gemini-3.5-transcribe",
        "google/gemini-3.5-transcribe",
    ),
    "gemini/gemini-3.7-flash": (
        "gemini/gemini-3.7-flash",
        "gemini-3.7-flash",
        "google.gemini-3.7-flash",
        "vertex_ai/gemini-3.7-flash",
        "google/gemini-3.7-flash",
        "nto.gemini-3.7-flash",
    ),
    "gemini/gemini-3.8-flash": (
        "gemini/gemini-3.8-flash",
        "nto.gemini-3.8-flash",
        "gemini-3.8-flash",
        "google.gemini-3.8-flash",
        "vertex_ai/gemini-3.8-flash",
        "google/gemini-3.8-flash",
    ),
    "gemini/gemini-4-argon": (
        "gemini/gemini-4-argon",
        GEMINI_4_ARGON_ROUTE,
        "gemini-4-argon",
        "google.gemini-4-argon",
        "vertex_ai/gemini-4-argon",
        "google/gemini-4-argon",
    ),
    "gemini/gemini-4-hydrogen": (
        "gemini/gemini-4-hydrogen",
        GEMINI_4_HYDROGEN_ROUTE,
        "gemini-4-hydrogen",
        "google.gemini-4-hydrogen",
        "vertex_ai/gemini-4-hydrogen",
        "google/gemini-4-hydrogen",
    ),
    "gemini/gemini-4-neon": (
        "gemini/gemini-4-neon",
        "nto.gemini-4-neon",
        "gemini-4-neon",
        "google.gemini-4-neon",
        "vertex_ai/gemini-4-neon",
        "google/gemini-4-neon",
    ),
    "anthropic/claude-opus-4-6": (
        "anthropic/claude-opus-4-6",
        "claude-opus-4-6",
        "anthropic.claude-4.6-opus",
        "bedrock/global.anthropic.claude-opus-4-6-v1",
        "bedrock/us.anthropic.claude-opus-4-6-v1",
        "anthropic/claude-4.6-opus",
    ),
}

MODEL_MATCH_TOKENS: dict[str, tuple[str, ...]] = {
    "gpt-5.3-codex": ("gpt", "5", "3", "codex"),
    "chatgpt/gpt-5.2": ("gpt", "5", "2"),
    "gemini/gemini-3.1-pro-preview": ("gemini", "3", "1", "pro", "preview"),
    "gemini/gemini-3.1-flash-lite": ("gemini", "3", "1", "flash", "lite"),
    TRANSCRIPTION_MODEL_ID: ("gemini", "3", "5", "transcribe"),
    "gemini/gemini-3.7-flash": ("gemini", "3", "7", "flash"),
    "gemini/gemini-3.8-flash": ("gemini", "3", "8", "flash"),
    "gemini/gemini-4-argon": ("gemini", "4", "argon"),
    "gemini/gemini-4-hydrogen": ("gemini", "4", "hydrogen"),
    "gemini/gemini-4-neon": ("gemini", "4", "neon"),
    "anthropic/claude-opus-4-6": ("claude", "opus", "4", "6"),
}

MODEL_EXCLUDED_TOKENS: dict[str, tuple[str, ...]] = {
    "chatgpt/gpt-5.2": ("codex",),
    "gemini/gemini-3.1-flash-lite": ("preview",),
    TRANSCRIPTION_MODEL_ID: ("live",),
    "gemini/gemini-3.7-flash": ("lite", "preview"),
    "gemini/gemini-3.8-flash": ("lite", "preview"),
    "gemini/gemini-4-argon": ("lite", "preview", "live", "audio", "image", "tts", "customtools"),
    "gemini/gemini-4-hydrogen": ("lite", "preview", "live", "audio", "image", "tts", "customtools"),
    "gemini/gemini-4-neon": ("lite", "preview", "live", "audio", "image", "tts", "customtools"),
}

class _HTTPResponse(Protocol):
    status_code: int

    def json(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class CatalogSnapshot:
    required_models: tuple[str, ...]
    supported_models: tuple[str, ...]
    available_models: frozenset[str]
    resolved_models_by_supported: dict[str, str]
    missing_required_models: tuple[str, ...]
    defaults_by_agent: dict[str, str]

    def to_response(self, *, model_provider: str) -> ModelOptionsResponse:
        return ModelOptionsResponse(
            model_provider=model_provider,
            required_models=list(self.required_models),
            defaults_by_agent=dict(self.defaults_by_agent),
            options=[
                ModelOptionStatus(
                    model=model_id,
                    available=(model_id in self.resolved_models_by_supported),
                    resolved_model=self.resolved_models_by_supported.get(model_id),
                )
                for model_id in self.supported_models
            ],
        )


class _UrllibResponse:
    def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict[str, Any]:
        return self._payload


def _default_http_get(url: str, *, headers: dict[str, str], timeout: float) -> _HTTPResponse:
    req = urllib_request.Request(url, method="GET", headers=headers)
    context = ssl.create_default_context(cafile=certifi.where())
    try:
        with urllib_request.urlopen(req, timeout=timeout, context=context) as response:
            status_code = int(getattr(response, "status", 200))
            body = response.read().decode("utf-8")
    except urllib_error.HTTPError as exc:
        with exc:
            body = exc.read().decode("utf-8")
        try:
            payload = json.loads(body) if body else {}
        except json.JSONDecodeError:
            payload = {}
        return _UrllibResponse(status_code=exc.code, payload=payload)
    except urllib_error.URLError as exc:
        raise RuntimeError("provider_litellm_models_unavailable") from exc

    try:
        payload = json.loads(body) if body else {}
    except json.JSONDecodeError as exc:
        raise RuntimeError("provider_litellm_models_invalid_json") from exc
    return _UrllibResponse(status_code=status_code, payload=payload)


def parse_model_ids(payload: dict[str, Any]) -> set[str]:
    data = payload.get("data")
    if not isinstance(data, list):
        return set()

    model_ids: set[str] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id")
        if isinstance(model_id, str) and model_id.strip():
            model_ids.add(model_id.strip())

        model_name = item.get("model_name")
        if isinstance(model_name, str) and model_name.strip():
            model_ids.add(model_name.strip())

        litellm_params = item.get("litellm_params")
        if isinstance(litellm_params, dict):
            inner_model = litellm_params.get("model")
            if isinstance(inner_model, str) and inner_model.strip():
                model_ids.add(inner_model.strip())

    return model_ids


def _normalize_tokens(model_id: str) -> tuple[str, ...]:
    normalized = re.sub(r"[^a-z0-9]+", "-", model_id.lower()).strip("-")
    if not normalized:
        return ()
    return tuple(token for token in normalized.split("-") if token)


def resolve_required_model(available_models: set[str] | frozenset[str], required_model_id: str) -> str | None:
    if required_model_id in available_models:
        return required_model_id

    aliases = MODEL_ID_ALIASES.get(required_model_id, (required_model_id,))
    for alias in aliases:
        if alias == required_model_id:
            continue
        if alias in available_models:
            return alias

    required_tokens = MODEL_MATCH_TOKENS.get(required_model_id)
    if required_tokens is None:
        return None
    excluded_tokens = set(MODEL_EXCLUDED_TOKENS.get(required_model_id, ()))

    candidates: dict[str, set[str]] = {}
    for model_id in available_models:
        tokens = set(_normalize_tokens(model_id))
        if not tokens:
            continue
        if not set(required_tokens).issubset(tokens):
            continue
        if excluded_tokens.intersection(tokens):
            continue
        candidates[model_id] = tokens
    if not candidates:
        return None

    for alias in aliases:
        if alias == required_model_id:
            continue
        alias_tokens = set(_normalize_tokens(alias))
        if not alias_tokens:
            continue
        for model_id in sorted(candidates):
            if alias_tokens.issubset(candidates[model_id]):
                return model_id
    return sorted(candidates)[0]


def resolve_supported_models(available_models: set[str] | frozenset[str]) -> dict[str, str]:
    resolved: dict[str, str] = {}
    for supported_model_id in SUPPORTED_MODEL_IDS:
        resolved_model = resolve_required_model(available_models, supported_model_id)
        if resolved_model is not None:
            resolved[supported_model_id] = resolved_model
    return resolved


def fetch_model_catalog(
    *,
    base_url: str,
    api_key: str,
    http_get: Callable[..., _HTTPResponse] = _default_http_get,
) -> CatalogSnapshot:
    normalized_base_url = (base_url or "").strip().rstrip("/")
    normalized_api_key = (api_key or "").strip()
    if not normalized_base_url:
        raise RuntimeError("provider_litellm_base_url_missing")
    if not normalized_api_key:
        raise RuntimeError("provider_litellm_api_key_missing")

    models_response = http_get(
        f"{normalized_base_url}/v1/models",
        headers={"Authorization": f"Bearer {normalized_api_key}"},
        timeout=10.0,
    )
    if int(models_response.status_code) >= 400:
        raise RuntimeError("provider_litellm_models_unavailable")

    models_payload = models_response.json()
    if not isinstance(models_payload, dict):
        raise RuntimeError("provider_litellm_models_invalid_payload")

    available_models = frozenset(parse_model_ids(models_payload))
    resolved_models = resolve_supported_models(available_models)
    required_models = required_model_ids()
    missing = tuple(sorted(model_id for model_id in required_models if model_id not in resolved_models))
    if missing:
        joined = ",".join(missing)
        raise RuntimeError(f"provider_litellm_required_models_missing:{joined}")

    return CatalogSnapshot(
        required_models=required_models,
        supported_models=SUPPORTED_MODEL_IDS,
        available_models=available_models,
        resolved_models_by_supported=resolved_models,
        missing_required_models=missing,
        defaults_by_agent=default_models_by_agent(),
    )


@lru_cache(maxsize=1)
def get_model_catalog_snapshot() -> CatalogSnapshot:
    settings = get_settings()
    return fetch_model_catalog(
        base_url=settings.litellm_base_url or "",
        api_key=settings.litellm_api_key or "",
    )


def get_model_options_snapshot() -> ModelOptionsResponse:
    settings = get_settings()
    if settings.model_provider.strip().lower() != "litellm":
        return ModelOptionsResponse(
            model_provider=settings.model_provider,
            required_models=list(required_model_ids()),
            defaults_by_agent=default_models_by_agent(),
            options=[
                ModelOptionStatus(model=model_id, available=False)
                for model_id in SUPPORTED_MODEL_IDS
            ],
        )
    snapshot = get_model_catalog_snapshot()
    return snapshot.to_response(model_provider=settings.model_provider)


def clear_model_catalog_cache() -> None:
    get_model_catalog_snapshot.cache_clear()
