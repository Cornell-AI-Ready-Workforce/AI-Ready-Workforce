from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID, uuid4

from app.providers.llm_call_context import LLMCallContext
from app.providers.registry import get_transcription_provider
from app.schemas.workspace import OralResponse
from app.schemas.sessions import Session
from app.services.instrument_snapshot import (
    require_instrument_snapshot,
    score_template_id_from_snapshot,
    session_scoring_policy_from_snapshot,
)
from app.repositories.store import store


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class OralDefenseRequirement:
    required: bool
    required_clip_types: tuple[str, ...]
    weight: float


DEFAULT_ORAL_CLIP_TYPES = ("presentation", "follow_up_1", "follow_up_2")
AUDIO_FORMAT_BY_MIME_TYPE = {
    "audio/mp4": "mp4",
    "audio/mpeg": "mp3",
    "audio/ogg": "ogg",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/webm": "webm",
}
ORAL_REQUIREMENTS_BY_TEMPLATE: dict[str, OralDefenseRequirement] = {
    "tpl_data_analyst": OralDefenseRequirement(required=True, required_clip_types=DEFAULT_ORAL_CLIP_TYPES, weight=0.15),
    "tpl_assessment_quality": OralDefenseRequirement(required=True, required_clip_types=DEFAULT_ORAL_CLIP_TYPES, weight=0.2),
    "tpl_assessment_ambiguity": OralDefenseRequirement(required=True, required_clip_types=DEFAULT_ORAL_CLIP_TYPES, weight=0.2),
    "tpl_revops_forecast_variance": OralDefenseRequirement(required=True, required_clip_types=DEFAULT_ORAL_CLIP_TYPES, weight=0.15),
}


def resolve_template_id_for_session(session: Session) -> str | None:
    return score_template_id_from_snapshot(
        session.instrument_snapshot,
        requested_template_id=None,
    )


def get_oral_defense_requirement(session: Session) -> OralDefenseRequirement:
    policy = session_scoring_policy_from_snapshot(
        session.instrument_snapshot
    )
    if policy.get("async_oral_defense_required") is True and policy.get("case_stage") != "defense":
        return OralDefenseRequirement(required=False, required_clip_types=(), weight=0.0)
    required_flag = policy.get("oral_defense_required")
    clip_types_raw = policy.get("oral_required_clip_types")
    if isinstance(required_flag, bool):
        required = required_flag
        clip_types = tuple(
            str(item).strip()
            for item in (clip_types_raw or [])
            if str(item).strip()
        ) or DEFAULT_ORAL_CLIP_TYPES
        weight_raw = policy.get("oral_weight")
        weight = float(weight_raw) if weight_raw is not None else 0.15
        return OralDefenseRequirement(required=required, required_clip_types=clip_types, weight=weight if required else 0.0)

    template_id = resolve_template_id_for_session(session)
    if template_id is None:
        return OralDefenseRequirement(required=False, required_clip_types=(), weight=0.0)
    return ORAL_REQUIREMENTS_BY_TEMPLATE.get(
        template_id,
        OralDefenseRequirement(required=False, required_clip_types=(), weight=0.0),
    )


def session_allows_fixture_oral_seed(session: Session) -> bool:
    policy = session_scoring_policy_from_snapshot(
        session.instrument_snapshot
    )
    demo_mode = str(policy.get("demo_mode", "")).strip().lower()
    if demo_mode != "fixture":
        instrument = require_instrument_snapshot(session.instrument_snapshot)
        demo_mode = str(instrument.get("generation_mode") or "").strip().lower()
        if demo_mode != "fixture":
            return False
    return get_oral_defense_requirement(session).required


def _normalize_requirement_key(clip_type: str, question_id: str | None) -> str:
    normalized_clip = clip_type.strip().lower()
    if normalized_clip == "presentation":
        return "presentation"
    if normalized_clip in {"follow_up_1", "follow_up_2"}:
        return normalized_clip
    if normalized_clip == "follow_up":
        normalized_question = (question_id or "").strip().lower()
        if normalized_question in {"follow_up_1", "q-1", "q1", "1"}:
            return "follow_up_1"
        if normalized_question in {"follow_up_2", "q-2", "q2", "2"}:
            return "follow_up_2"
        return "follow_up"
    return normalized_clip


def transcribe_oral_response(
    file_bytes: bytes,
    content_type: str,
    *,
    tenant_id: str,
    session_id: str,
    purpose: str,
) -> dict[str, str | None]:
    normalized_content_type = content_type.partition(";")[0].strip().lower()
    audio_format = AUDIO_FORMAT_BY_MIME_TYPE.get(normalized_content_type)
    if audio_format is None:
        raise RuntimeError("audio_transcription_media_type_unsupported")
    provider = get_transcription_provider(tenant_id=tenant_id, max_retries=0)
    response = provider.transcribe_audio(
        file_bytes,
        audio_format=audio_format,
        context=LLMCallContext(
            tenant_id=tenant_id,
            session_id=session_id,
            purpose=purpose,
        ),
    )
    transcript_text = response.content
    if not transcript_text.strip():
        raise RuntimeError("audio_transcription_empty_transcript")
    return {
        "transcript_text": transcript_text.strip(),
        "transcription_model": response.model,
        "request_id": None,
    }


def create_oral_response(
    *,
    session_id: UUID,
    clip_type: str,
    question_id: str | None,
    duration_ms: int,
    mime_type: str,
    transcript_text: str,
    transcription_model: str,
    request_id: str | None,
    audio_retained: bool,
    audio_bytes: bytes | None,
) -> OralResponse:
    now = _utc_now()
    response = OralResponse(
        id=uuid4(),
        session_id=session_id,
        question_id=question_id,
        clip_type=clip_type,
        duration_ms=duration_ms,
        mime_type=mime_type,
        status="transcribed",
        transcript_text=transcript_text,
        transcription_model=transcription_model,
        request_id=request_id,
        audio_retained=audio_retained,
        created_at=now,
        updated_at=now,
    )
    row = response.model_dump(mode="json")
    row["audio_blob_b64"] = base64.b64encode(audio_bytes).decode("ascii") if audio_retained and audio_bytes else None
    store.session_oral_responses[response.id] = row
    return response


def list_oral_responses(session_id: UUID) -> list[OralResponse]:
    items: list[OralResponse] = []
    for payload in store.session_oral_responses.values_where(session_id=str(session_id)):
        filtered = {key: value for key, value in payload.items() if key != "audio_blob_b64"}
        items.append(OralResponse.model_validate(filtered))
    items.sort(key=lambda item: item.created_at)
    return items


def _build_transcript_bundle(responses: list[OralResponse]) -> str:
    sections: list[str] = []
    for response in responses:
        header = f"[{response.clip_type}]"
        if response.question_id:
            header = f"{header} question={response.question_id}"
        sections.append(f"{header}\n{response.transcript_text.strip()}")
    return "\n\n".join(section for section in sections if section.strip())


def build_oral_objective_metrics(
    responses: list[OralResponse],
    *,
    required_clip_types: list[str],
) -> dict[str, int]:
    completed = [response for response in responses if response.status == "transcribed"]
    return {
        "oral_clip_count": len(responses),
        "oral_completed_clip_count": len(completed),
        "oral_transcription_success_count": len(completed),
        "oral_required_clip_count": len(required_clip_types),
        "oral_total_duration_ms": sum(max(0, int(response.duration_ms)) for response in completed),
        "oral_transcription_failures": sum(1 for response in responses if response.status != "transcribed"),
    }


def oral_requirements_error(session: Session) -> str | None:
    requirement = get_oral_defense_requirement(session)
    if not requirement.required:
        return None

    fulfilled = {
        _normalize_requirement_key(item.clip_type, item.question_id): item
        for item in list_oral_responses(session.id)
        if item.status == "transcribed"
    }
    missing = [clip for clip in requirement.required_clip_types if clip not in fulfilled]
    if not missing:
        return None
    return f"oral_response_missing: missing required oral clips: {', '.join(missing)}"


def build_oral_transcript_bundle(session_id: UUID) -> str:
    responses = list_oral_responses(session_id)
    if not responses:
        return ""
    return _build_transcript_bundle(responses)


def oral_metrics(session_id: UUID) -> dict[str, int]:
    responses = list_oral_responses(session_id)
    session_payload = store.sessions.get(session_id)
    required_clip_types = []
    if session_payload is not None:
        requirement = get_oral_defense_requirement(Session.model_validate(session_payload))
        required_clip_types = list(requirement.required_clip_types)
    return build_oral_objective_metrics(responses, required_clip_types=required_clip_types)
