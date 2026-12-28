from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, replace
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute

from app.api.v1.endpoints import candidate_workspace, oral_responses, workspace_dictation
from app.core.security import UserContext
from app.providers import model_catalog
from app.providers.contracts import ProviderOutput
from app.providers.registry import invalidate_tenant_provider_cache
from app.schemas.workspace import OralResponse
from app.services.oral_responses import transcribe_oral_response
from app.services.workspace_dictation import MAX_DICTATION_BYTES


@dataclass
class _StubTranscriptionProvider:
    content: str = "Verbatim transcript."
    error: Exception | None = None
    model: str = "gemini/gemini-3.7-flash"

    def __post_init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    def transcribe_audio(self, audio_bytes, *, audio_format, context):
        self.calls.append(
            {
                "audio_bytes": audio_bytes,
                "audio_format": audio_format,
                "context": context,
            }
        )
        if self.error is not None:
            raise self.error
        return ProviderOutput(
            content=self.content,
            model=self.model,
            provider="litellm",
            latency_ms=1,
        )


@pytest.mark.parametrize(
    ("mime_type", "expected_format"),
    [
        ("audio/mp4", "mp4"),
        ("audio/mpeg", "mp3"),
        ("audio/ogg", "ogg"),
        ("audio/wav", "wav"),
        ("audio/x-wav", "wav"),
        ("audio/webm", "webm"),
        ("audio/webm; codecs=opus", "webm"),
    ],
)
def test_transcription_maps_mime_type_and_builds_tenant_session_context(
    monkeypatch,
    mime_type,
    expected_format,
):
    provider = _StubTranscriptionProvider()
    provider_request: dict[str, object] = {}

    def get_provider(**kwargs):
        provider_request.update(kwargs)
        return provider

    monkeypatch.setattr(
        "app.services.oral_responses.get_transcription_provider",
        get_provider,
    )

    result = transcribe_oral_response(
        b"audio",
        mime_type,
        tenant_id="tenant_a",
        session_id="session-1",
        purpose="workspace_dictation",
    )

    assert result == {
        "transcript_text": "Verbatim transcript.",
        "transcription_model": "gemini/gemini-3.7-flash",
        "request_id": None,
    }
    assert provider.calls[0]["audio_bytes"] == b"audio"
    assert provider.calls[0]["audio_format"] == expected_format
    assert provider_request == {"tenant_id": "tenant_a", "max_retries": 0}
    context = provider.calls[0]["context"]
    assert context.tenant_id == "tenant_a"
    assert context.session_id == "session-1"
    assert context.purpose == "workspace_dictation"


@pytest.mark.parametrize("ai_policy", [
    {"model_id": "anthropic/claude-opus-4-6", "thinking_budget_tokens": 2048},
    {"model_id": "chatgpt/gpt-5.2", "reasoning_effort": "xhigh"},
], ids=["thinking-budget", "xhigh"])
def test_transcription_pins_model_despite_tenant_policy(client, admin_headers, monkeypatch, ai_policy):
    response = client.put(
        "/v1/admin/tenant/config",
        headers=admin_headers,
        json={"ai_policy": ai_policy},
    )
    assert response.status_code == 200
    snapshot = model_catalog.get_model_catalog_snapshot()
    snapshot = replace(
        snapshot,
        available_models=snapshot.available_models | {"nto.gemini-3.5-transcribe"},
        resolved_models_by_supported={
            **snapshot.resolved_models_by_supported,
            "gemini/gemini-3.5-transcribe": "nto.gemini-3.5-transcribe",
        },
    )
    monkeypatch.setattr("app.providers.litellm_provider.get_model_catalog_snapshot", lambda: snapshot)
    completion = Mock(return_value={
        "model": "nto.gemini-3.5-transcribe",
        "choices": [{"message": {"content": "Verbatim transcript."}}],
    })
    monkeypatch.setattr("app.providers.litellm_provider._default_completion_fn", completion)
    monkeypatch.setattr("app.db.llm_call_records.record_llm_call", lambda **_kwargs: None)
    invalidate_tenant_provider_cache("tenant_a")
    try:
        result = transcribe_oral_response(
            b"audio", "audio/webm", tenant_id="tenant_a", session_id="session-1",
            purpose="oral_response_transcription",
        )
    finally:
        invalidate_tenant_provider_cache("tenant_a")

    completion.assert_called_once()
    assert completion.call_args.kwargs["model"] == "nto.gemini-3.5-transcribe"
    assert completion.call_args.kwargs["temperature"] == 0
    assert "extra_body" not in completion.call_args.kwargs
    assert result["transcript_text"] == "Verbatim transcript."


def test_transcription_rejects_empty_provider_text(monkeypatch):
    provider = _StubTranscriptionProvider(content=" \n ")
    monkeypatch.setattr(
        "app.services.oral_responses.get_transcription_provider",
        lambda **_kwargs: provider,
    )

    with pytest.raises(RuntimeError, match="audio_transcription_empty_transcript"):
        transcribe_oral_response(
            b"audio",
            "audio/webm",
            tenant_id="tenant_a",
            session_id="session-1",
            purpose="oral_response_transcription",
        )


def test_transcription_propagates_provider_error(monkeypatch):
    provider_error = RuntimeError("provider_litellm_unavailable")
    provider = _StubTranscriptionProvider(error=provider_error)
    monkeypatch.setattr(
        "app.services.oral_responses.get_transcription_provider",
        lambda **_kwargs: provider,
    )

    with pytest.raises(RuntimeError) as caught:
        transcribe_oral_response(
            b"audio",
            "audio/webm",
            tenant_id="tenant_a",
            session_id="session-1",
            purpose="workspace_dictation",
        )

    assert caught.value is provider_error


@pytest.fixture
def upload_app(monkeypatch):
    app = FastAPI()
    app.include_router(oral_responses.router)
    app.include_router(candidate_workspace.router)
    user = UserContext(role="candidate", user_id="candidate_1", organization_id="tenant_a", org_slug="tenant-a")
    for route in [*oral_responses.router.routes, *candidate_workspace.router.routes]:
        if isinstance(route, APIRoute):
            for dependency in route.dependant.dependencies:
                app.dependency_overrides[dependency.call] = lambda: user
    session = {"policy": {"raw_content_opt_in": True}}
    for module in (oral_responses, workspace_dictation):
        monkeypatch.setattr(module, "get_session_for_access", lambda *a, **kw: session)
    monkeypatch.setattr(oral_responses, "require_candidate_session_mutable", lambda *a: None)
    monkeypatch.setattr(oral_responses, "require_assessment_preflight_acknowledgement", lambda *a: None)
    monkeypatch.setattr(oral_responses.session_repository, "get_session", lambda *a: session)
    monkeypatch.setattr(oral_responses.session_repository, "append_events", lambda *a, **kw: None)
    monkeypatch.setattr(oral_responses, "audit", lambda *a: None)
    monkeypatch.setattr(workspace_dictation, "_require_workspace_mutable", lambda *a: None)
    monkeypatch.setattr(workspace_dictation, "effective_workspace_dictation_mode", lambda *a: "participant")
    monkeypatch.setattr(
        oral_responses.oral_response_service, "create_oral_response",
        lambda **kw: OralResponse.model_validate(kw),
    )

    @app.get("/cheap")
    async def cheap():
        return {"ok": True}

    return app


@pytest.mark.parametrize("kind", ["oral", "dictation"])
def test_transcription_does_not_block_concurrent_request(upload_app, monkeypatch, kind):
    entered, finished = Event(), Event()

    def transcribe(*args, **kwargs):
        entered.set()
        time.sleep(2)
        finished.set()
        return {
            "transcript_text": "test", "transcription_model": "fake", "request_id": None,
            "transcript": "test", "receipt_id": str(uuid4()), "provider": "fake", "model": "fake",
            "retention_state": "raw_audio_not_retained",
        }

    if kind == "oral":
        monkeypatch.setattr(oral_responses.oral_response_service, "transcribe_oral_response", transcribe)
        path = "oral-responses"
    else:
        monkeypatch.setattr(workspace_dictation, "transcribe_workspace_dictation", transcribe)
        path = "workspace/dictation/transcribe"

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=upload_app), base_url="http://test") as client:
            upload = asyncio.create_task(client.post(
                f"/v1/sessions/{uuid4()}/{path}",
                data={"clip_type": "presentation", "duration_ms": "1000"},
                files={"file": ("audio.webm", b"audio", "audio/webm")},
            ))
            try:
                assert await asyncio.to_thread(entered.wait, 5)
                response = await client.get("/cheap")
                assert response.status_code == 200
                assert not finished.is_set(), "cheap request waited for the 2 s transcription"
            finally:
                response = await upload
                assert response.status_code == 201, response.text

    asyncio.run(exercise())


def test_oversized_oral_upload_is_413_before_transcription(upload_app, monkeypatch):
    calls = []

    def transcribe(*args, **kwargs):
        calls.append(True)
        return {"transcript_text": "test", "transcription_model": "fake", "request_id": None}

    monkeypatch.setattr(oral_responses.oral_response_service, "transcribe_oral_response", transcribe)

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=upload_app), base_url="http://test") as client:
            response = await client.post(
                f"/v1/sessions/{uuid4()}/oral-responses",
                data={"clip_type": "presentation", "duration_ms": "1000"},
                files={"file": ("audio.webm", b"x" * (MAX_DICTATION_BYTES + 1), "audio/webm")},
            )
        assert response.status_code == 413, response.text
        assert not calls

    asyncio.run(exercise())
