"""Hash actual prepared scoring inputs and recheck their raw evidence under publication locks."""

from dataclasses import asdict, replace
from typing import Any

from aiw_scoring.engine_api import card_assets_digest, checkpoint_digest

from app.events.scoring_evidence import SCORING_EVIDENCE_RULES


EVENT_BOUNDARY_VERSION = 1


def messages_at_boundary(events: list[dict], messages: list[dict], boundary: int) -> list[dict]:
    before: set[str] = set()
    after: set[str] = set()
    for event in events:
        payload = event.get("payload")
        if event.get("event_type") != "workspace_message_appended" or not isinstance(payload, dict):
            continue
        message_id = payload.get("message_id")
        if isinstance(message_id, str):
            (before if event["stream_position"] <= boundary else after).add(message_id)
    outside = after - before
    # Unlinked rows remain visible; missing evidence is not a reason to discard a message.
    return [row for row in messages if row.get("message_id") not in outside]


def validate_event_boundaries(receipt: Any, session_ids: set[str]) -> dict[str, int]:
    if not isinstance(receipt, dict) or "event_boundaries" not in receipt:
        raise RuntimeError("steps_checkpoint_original_boundary_missing")
    boundaries = receipt["event_boundaries"]
    if (type(receipt.get("event_boundary_version")) is not int
            or receipt["event_boundary_version"] != EVENT_BOUNDARY_VERSION
            or not isinstance(boundaries, dict) or set(boundaries) != session_ids
            or any(type(value) is not int or value < 0 for value in boundaries.values())):
        raise RuntimeError("steps_checkpoint_event_boundary_invalid")
    return dict(boundaries)


def clip_event_records(records: Any, task1: Any, boundaries: dict) -> tuple[Any, Any]:
    expected = {records.session_id} | ({task1.trace.session_id} if task1 is not None else set())
    validate_event_boundaries(dict(event_boundary_version=EVENT_BOUNDARY_VERSION,
                                   event_boundaries=boundaries), expected)

    def clipped(value: Any) -> Any:
        boundary = boundaries[value.session_id]
        return replace(value, workspace_messages=messages_at_boundary(value.events, value.workspace_messages, boundary),
                       events=[event for event in value.events if event["stream_position"] <= boundary])

    return clipped(records), replace(task1, trace=clipped(task1.trace)) if task1 is not None else None


def evidence_digest(records: Any, task1: Any) -> str:
    def trace(value: Any) -> dict:
        data = asdict(value)
        data["sessions"] = [{key: row.get(key) for key in (
            "id", "policy", "instrument_snapshot", "final_response", "started_at", "raw_content_purged_at",
        )} for row in data["sessions"]]
        data["events"] = [row for row in data["events"] if row["event_type"] in SCORING_EVIDENCE_RULES]
        return data

    previous = None if task1 is None else dict(
        trace=trace(task1.trace), feedback=task1.session_record, chat=task1.feedback_chat_messages,
        seeds=task1.seed_revisions,
        provenance=task1.provenance,
    )
    return checkpoint_digest(dict(records=trace(records), task1=previous))


def binding_manifest(*, job: Any, inputs: Any, prepared: Any, effective: dict, wording: Any,
                     records: Any, task1: Any, prior: Any, pins: dict, engine_sha: str,
                     route: str, evidence: dict, writing: str, rewrite: str, any_time: bool,
                     judge_effort: str, card_effort: str) -> dict:
    return dict(
        version=2, tenant_id=job.tenant_id, session_id=records.session_id, job_id=job.id,
        event_boundary_version=EVENT_BOUNDARY_VERSION, event_boundaries=inputs.event_boundaries,
        task=records.task, person_sha256=checkpoint_digest(records.person_key),
        instrument_sha256=checkpoint_digest(inputs.session.instrument_snapshot),
        input_stream_position=max((event["stream_position"] for event in inputs.events), default=None),
        packet_sha256=checkpoint_digest(prepared.packet.text), context_sha256=checkpoint_digest(prepared.context),
        facts_sha256=checkpoint_digest(effective), scorer_pins={**pins, "engine_sha": engine_sha,
            "model_route": route, "reasoning_effort": judge_effort},
        card_effort=card_effort, card_assets_sha256=card_assets_digest(any_time=any_time),
        wording_sha256=checkpoint_digest(asdict(wording)), writing_sha256=checkpoint_digest(writing),
        rewrite_sha256=checkpoint_digest(rewrite), card_evidence_sha256=checkpoint_digest(evidence),
        input_sha256=evidence_digest(records, task1),
        prior_sha256=checkpoint_digest(prior.model_dump(mode="json") if prior is not None else None),
    )


def check_protected(db: Any, *, tenant_id: str, session_id: str, expected: str, boundaries: dict) -> None:
    from app.services.steps_records import steps_packet_inputs

    records, task1 = steps_packet_inputs(tenant_id=tenant_id, session_id=session_id, db=db)
    records, task1 = clip_event_records(records, task1, boundaries)
    if evidence_digest(records, task1) != expected:
        raise RuntimeError("steps_checkpoint_input_changed")
