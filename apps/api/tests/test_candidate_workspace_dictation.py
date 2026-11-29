from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import pytest

from helpers import create_frozen_session

from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.db.router import get_session_for_tenant
from app.services.workspace_dictation import purge_workspace_dictation_recordings


def _purge_dictation(session_id: str) -> tuple[int, bool]:
    with get_session_for_tenant("tenant_a") as db:
        result = purge_workspace_dictation_recordings(
            db, tenant_id="tenant_a", session_id=session_id, purged_at=datetime.now(timezone.utc))
        db.commit()
    return result


def _session(
    *,
    mode: str,
    is_preview: bool,
    raw_content_opt_in: bool = True,
) -> str:
    session = create_frozen_session(
        candidate_id="candidate_1",
        policy={
            "assessment_mode": "assessment",
            "workspace_runtime": "candidate_workspace",
            "dictation_mode": mode,
            "is_preview": is_preview,
            "raw_content_opt_in": raw_content_opt_in,
        },
        status="active",
    )
    session = session.model_copy(update={"is_preview": is_preview})
    session_repository.save_session(session)
    session_repository.append_events(
        session.id,
        [
            {
                "event_type": "candidate_preflight_acknowledged",
                "payload": {},
            }
        ],
        producer="session_lifecycle",
    )
    return str(session.id)


def test_internal_preview_dictation_persists_governed_raw_audio_and_transcript(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    session_id = _session(mode="internal_test", is_preview=True)
    audio = b"synthetic-webm-audio"
    monkeypatch.setattr(
        "app.services.workspace_dictation.transcribe_oral_response",
        lambda *_args, **_kwargs: {
            "transcript_text": "Compare the current plan with the source.",
            "transcription_model": "gemini/gemini-3.7-flash",
            "request_id": "provider-request-1",
        },
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/dictation/transcribe",
        headers=candidate_headers,
        data={"duration_ms": "1250"},
        files={"file": ("dictation.webm", audio, "audio/webm")},
    )

    assert response.status_code == 201, response.text
    assert response.json() == {
        "transcript": "Compare the current plan with the source.",
        "receipt_id": response.json()["receipt_id"],
        "provider": "litellm",
        "model": "gemini/gemini-3.7-flash",
        "retention_state": "raw_audio_retained",
    }
    assert response.json()["receipt_id"]
    assert not any(
        str(row.get("session_id")) == session_id
        for row in store.session_oral_responses.values()
    )
    recording = store.workspace_dictation_recordings[response.json()["receipt_id"]]
    assert recording["session_id"] == session_id
    assert recording["status"] == "transcribed"
    assert recording["mime_type"] == "audio/webm"
    assert recording["audio_bytes"] == audio
    assert recording["audio_retained"] is True
    assert recording["audio_sha256"] == hashlib.sha256(audio).hexdigest()
    assert recording["transcript_text"] == (
        "Compare the current plan with the source."
    )
    assert recording["transcript_sha256"] == hashlib.sha256(
        b"Compare the current plan with the source."
    ).hexdigest()
    assert recording["provider_request_id"] == "provider-request-1"
    assert recording["error_code"] is None
    receipt = session_repository.list_events(session_id)[-1]
    assert receipt["event_type"] == "workspace_dictation_transcribed"
    assert receipt["payload"] == {
        "receipt_id": response.json()["receipt_id"],
        "provider": "litellm",
        "model": "gemini/gemini-3.7-flash",
        "provider_request_id": "provider-request-1",
        "audio_sha256": hashlib.sha256(audio).hexdigest(),
        "transcript_sha256": hashlib.sha256(
            b"Compare the current plan with the source."
        ).hexdigest(),
        "duration_ms": 1250,
        "size_bytes": len(audio),
        "latency_ms": receipt["payload"]["latency_ms"],
        "retention_state": "raw_audio_retained",
    }
    serialized_event = json.dumps(receipt)
    assert "synthetic-webm-audio" not in serialized_event
    assert "Compare the current plan" not in serialized_event


def test_participant_dictation_transcribes_when_the_session_mode_allows_it(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "app.services.workspace_dictation.transcribe_oral_response",
        lambda *_args, **_kwargs: {
            "transcript_text": "Use the selected source in the current draft.",
            "transcription_model": "gemini/gemini-3.7-flash",
            "request_id": None,
        },
    )
    participant_session = _session(mode="participant", is_preview=False)

    response = client.post(
        f"/v1/sessions/{participant_session}/workspace/dictation/transcribe",
        headers=candidate_headers,
        data={"duration_ms": "1000"},
        files={"file": ("dictation.webm", b"audio", "audio/webm")},
    )

    assert response.status_code == 201, response.text
    assert response.json()["transcript"] == (
        "Use the selected source in the current draft."
    )
    assert response.json()["retention_state"] == "raw_audio_retained"


def test_dictation_opt_out_retains_hashes_and_operational_metadata_only(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "app.services.workspace_dictation.transcribe_oral_response",
        lambda *_args, **_kwargs: {
            "transcript_text": "Do not retain this transcript.",
            "transcription_model": "gemini/gemini-3.7-flash",
            "request_id": "provider-request-opt-out",
        },
    )
    session_id = _session(
        mode="internal_test",
        is_preview=True,
        raw_content_opt_in=False,
    )
    audio = b"opted-out-audio"

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/dictation/transcribe",
        headers=candidate_headers,
        data={"duration_ms": "1000"},
        files={"file": ("dictation.webm", audio, "audio/webm")},
    )

    assert response.status_code == 201, response.text
    assert response.json()["retention_state"] == "raw_audio_not_retained"
    recording = store.workspace_dictation_recordings[response.json()["receipt_id"]]
    assert recording["status"] == "transcribed"
    assert recording["audio_retained"] is False
    assert recording["audio_bytes"] is None
    assert recording["transcript_text"] is None
    assert recording["audio_sha256"] == hashlib.sha256(audio).hexdigest()
    assert recording["transcript_sha256"] == hashlib.sha256(
        b"Do not retain this transcript."
    ).hexdigest()
    assert recording["provider_request_id"] == "provider-request-opt-out"


def test_in_flight_purge_prevents_transcript_resurrection(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    session_id = _session(mode="internal_test", is_preview=True)

    def transcribe_after_purge(*_args, **_kwargs):
        cleared, marker_created = _purge_dictation(session_id)
        assert cleared == 1
        assert marker_created is True
        return {
            "transcript_text": "This transcript must not be restored.",
            "transcription_model": "gemini/gemini-3.7-flash",
            "request_id": "provider-request-after-purge",
        }

    monkeypatch.setattr(
        "app.services.workspace_dictation.transcribe_oral_response",
        transcribe_after_purge,
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/dictation/transcribe",
        headers=candidate_headers,
        data={"duration_ms": "1000"},
        files={"file": ("dictation.webm", b"audio", "audio/webm")},
    )

    assert response.status_code == 201, response.text
    assert response.json()["retention_state"] == "raw_audio_not_retained"
    recording = store.workspace_dictation_recordings[response.json()["receipt_id"]]
    assert recording["audio_bytes"] is None
    assert recording["transcript_text"] is None
    assert recording["raw_content_purged_at"] is not None


def test_prior_session_purge_marker_prevents_late_raw_receipt(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    session_id = _session(mode="internal_test", is_preview=True)
    assert _purge_dictation(session_id) == (0, True)
    monkeypatch.setattr(
        "app.services.workspace_dictation.transcribe_oral_response",
        lambda *_args, **_kwargs: {
            "transcript_text": "Return this draft without retaining it.",
            "transcription_model": "gemini/gemini-3.7-flash",
            "request_id": "provider-request-after-marker",
        },
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/dictation/transcribe",
        headers=candidate_headers,
        data={"duration_ms": "1000"},
        files={"file": ("dictation.webm", b"late audio", "audio/webm")},
    )

    assert response.status_code == 201, response.text
    assert response.json()["retention_state"] == "raw_audio_not_retained"
    recording = store.workspace_dictation_recordings[response.json()["receipt_id"]]
    assert recording["status"] == "transcribed"
    assert recording["audio_bytes"] is None
    assert recording["transcript_text"] is None
    assert recording["raw_content_purged_at"] is None


def test_in_flight_purge_then_provider_failure_does_not_restore_raw_content(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    session_id = _session(mode="internal_test", is_preview=True)

    def fail_after_purge(*_args, **_kwargs):
        assert _purge_dictation(session_id) == (1, True)
        raise RuntimeError("provider failure after purge")

    monkeypatch.setattr(
        "app.services.workspace_dictation.transcribe_oral_response",
        fail_after_purge,
    )

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/dictation/transcribe",
        headers=candidate_headers,
        data={"duration_ms": "1000"},
        files={"file": ("dictation.webm", b"audio", "audio/webm")},
    )

    assert response.status_code == 502, response.text
    failure = session_repository.list_events(session_id)[-1]
    assert failure["payload"]["retention_state"] == "raw_audio_not_retained"
    recording = store.workspace_dictation_recordings[failure["payload"]["receipt_id"]]
    assert recording["status"] == "failed"
    assert recording["model"] == "gemini/gemini-3.5-transcribe"
    assert recording["audio_bytes"] is None
    assert recording["transcript_text"] is None
    assert recording["raw_content_purged_at"] is not None


def test_dictation_mode_rejects_off_and_invalid_session_modes(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    transcribe = lambda *_args, **_kwargs: {  # These modes should fail before transcription.
        "transcript_text": "Should not run.",
        "transcription_model": "test",
        "request_id": None,
    }
    monkeypatch.setattr(
        "app.services.workspace_dictation.transcribe_oral_response",
        transcribe,
    )
    off_session = _session(mode="off", is_preview=True)
    false_internal_session = _session(mode="internal_test", is_preview=False)

    for session_id in (
        off_session,
        false_internal_session,
    ):
        response = client.post(
            f"/v1/sessions/{session_id}/workspace/dictation/transcribe",
            headers=candidate_headers,
            data={"duration_ms": "1000"},
            files={"file": ("dictation.webm", b"audio", "audio/webm")},
        )
        assert response.status_code == 403
        assert response.json()["detail"] == "workspace_dictation_unavailable"


def test_dictation_rejects_invalid_media_duration_and_size_before_provider(
    client,
    candidate_headers,
    monkeypatch,
) -> None:
    session_id = _session(mode="internal_test", is_preview=True)
    transcribe_calls: list[bytes] = []
    monkeypatch.setattr(
        "app.services.workspace_dictation.transcribe_oral_response",
        lambda audio, *_args, **_kwargs: transcribe_calls.append(audio),
    )
    cases = (
        ("0", "dictation.webm", b"audio", "audio/webm", "workspace_dictation_duration_invalid"),
        ("1000", "dictation.txt", b"audio", "text/plain", "workspace_dictation_media_type_invalid"),
        ("1000", "dictation.webm", b"a" * (8 * 1024 * 1024 + 1), "audio/webm", "workspace_dictation_too_large"),
    )

    for duration_ms, filename, audio, media_type, detail in cases:
        response = client.post(
            f"/v1/sessions/{session_id}/workspace/dictation/transcribe",
            headers=candidate_headers,
            data={"duration_ms": duration_ms},
            files={"file": (filename, audio, media_type)},
        )
        assert response.status_code == 400
        assert response.json()["detail"] == detail
    assert transcribe_calls == []


@pytest.mark.parametrize(
    ("is_preview", "frozen_mode", "expected_mode"),
    [
        (True, "off", "off"),
        (True, "internal_test", "internal_test"),
        (True, "participant", "off"),
        (True, "unknown", "off"),
        (False, "off", "off"),
        (False, "internal_test", "off"),
        (False, "participant", "participant"),
        (False, "unknown", "off"),
    ],
)
def test_session_contract_returns_only_the_effective_dictation_mode(
    client,
    candidate_headers,
    *,
    is_preview: bool,
    frozen_mode: str,
    expected_mode: str,
) -> None:
    session_id = _session(mode=frozen_mode, is_preview=is_preview)

    response = client.get(
        f"/v1/sessions/{session_id}",
        headers=candidate_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["policy"]["dictation_mode"] == expected_mode


@pytest.mark.parametrize("fault_kind", ["empty_response", "gateway"])
def test_dictation_provider_failure_is_sanitized_and_content_minimized(
    client,
    candidate_headers,
    monkeypatch,
    caplog,
    fault_kind,
) -> None:
    import base64
    import httpx
    from litellm import BadGatewayError

    from app.providers.litellm_provider import AUDIO_TRANSCRIPTION_INSTRUCTION, LiteLLMProvider
    from app.providers.model_catalog import SUPPORTED_MODEL_IDS

    session_id = _session(mode="internal_test", is_preview=True)
    def completion(**kwargs):
        if fault_kind == "gateway":
            instruction, audio = kwargs["messages"][0]["content"]
            raise BadGatewayError(
                message=f"provider secret must not escape {instruction['text']} {audio['input_audio']['data']}",
                model="test", llm_provider="openai",
                response=httpx.Response(502, request=httpx.Request("POST", "https://gateway.test")),
            )
        return {"choices": [{"message": {"content": None}}]}

    provider = LiteLLMProvider(agent_type="assistant", available_models=set(SUPPORTED_MODEL_IDS), completion_fn=completion)
    monkeypatch.setattr(
        "app.services.oral_responses.get_transcription_provider", lambda **_kwargs: provider,
    )
    caplog.set_level("INFO", logger="aiw.llm")

    response = client.post(
        f"/v1/sessions/{session_id}/workspace/dictation/transcribe",
        headers=candidate_headers,
        data={"duration_ms": "1000"},
        files={"file": ("dictation.webm", b"sensitive audio", "audio/webm")},
    )

    assert response.status_code == 502
    assert response.json()["detail"] == "workspace_dictation_transcription_failed"
    failure = session_repository.list_events(session_id)[-1]
    assert failure["event_type"] == "workspace_dictation_failed"
    recording = store.workspace_dictation_recordings[failure["payload"]["receipt_id"]]
    assert recording["status"] == "failed"
    assert recording["audio_retained"] is True
    assert recording["audio_bytes"] == b"sensitive audio"
    assert recording["transcript_text"] is None
    assert recording["transcript_sha256"] is None
    assert recording["error_code"] == "workspace_dictation_transcription_failed"
    failed = next(json.loads(record.getMessage()) for record in caplog.records
                  if record.name == "aiw.llm" and json.loads(record.getMessage())["event"] == "llm_call_failed")
    assert failed["purpose"] == "workspace_dictation"
    if fault_kind == "gateway":
        assert failed["error_code"] == failed["status_code"] == 502
        assert "error_class=BadGatewayError" in failed["error_detail"]
    else:
        assert failed["error_code"] == failed["provider_error_code"] == "provider_litellm_empty_response"
        assert "provider_litellm_empty_response" in failed["error_detail"]
        assert "error_class=RuntimeError" in failed["error_detail"]
    serialized = json.dumps(failure)
    assert "provider secret" not in serialized
    assert "sensitive audio" not in serialized
    assert "provider secret" not in caplog.text
    assert "sensitive audio" not in caplog.text
    assert base64.b64encode(b"sensitive audio").decode("ascii") not in caplog.text
    assert AUDIO_TRANSCRIPTION_INSTRUCTION not in caplog.text
