"""Validate and freeze score inputs, then record the score attempt."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, cast
from uuid import UUID

from app.models.jobs import JobRunModel
from app.projections import (
    load_stream_slice,
    scoring_input,
)
from app.projections.scoring_input import ScoringInput, scoring_events
from app.projections.stream import StreamSlice
from app.schemas.contracts import (
    Report,
)
from app.schemas.cases import (
    Rubric,
)
from app.schemas.sessions import (
    Session,
)
from app.services.evaluation_job_support import (
    _rubric_with_oral_dimension,
    _score_run_lineage,
)
from app.services.instrument_snapshot import (
    InstrumentSnapshotError,
    require_instrument_snapshot,
    reviewer_key_text_from_snapshot,
    rubric_from_snapshot,
    score_template_id_from_snapshot,
)
from app.services.oral_responses import (
    build_oral_transcript_bundle,
    get_oral_defense_requirement,
    oral_requirements_error,
)
from app.repositories.runtime import session_repository
from app.schemas.score_protocols import frozen_scoring_protocol
from app.services.score_job_inputs import (
    _candidate_response_sections,
    _session_deliverable_text,
)
from app.services import score_job_lifecycle


@dataclass(frozen=True)
class ScoreJobInputs:
    session: Session
    mode: str
    full_stream: StreamSlice
    events: list[dict[str, Any]]
    rubric: Rubric
    projected: ScoringInput
    task_family_version: str
    event_boundaries: dict[str, int]


@dataclass(frozen=True)
class ScoreAttempt:
    id: str
    rubric_owner_tenant_id: str | None
    template_id: str | None
    resumed_report: Report | None


def prepare_score_job(job: JobRunModel) -> tuple[ScoreJobInputs, ScoreAttempt]:
    session_id = UUID(job.request_payload["session_id"])
    session = session_repository.get_session(session_id)
    if session is None:
        raise RuntimeError("session_not_found")
    protocol = frozen_scoring_protocol(session.instrument_snapshot.get("flow_config"))
    # L539: only steps_v1 scores; any other protocol is refused before any model call.
    if protocol != "steps_v1":
        raise ValueError(f"scoring_protocol_retired:{protocol}")
    mode = str(job.request_payload.get("mode", "live")).strip().lower()
    from app.services.steps_scoring import steps_engine_sha

    if mode != "live":
        raise ValueError(f"steps_v1_{mode}_mode_unsupported")
    engine_sha = steps_engine_sha()
    if session.status != "submitted":
        from app.services.score_run import get_current_score_run

        current = (
            get_current_score_run(tenant_id=job.tenant_id, session_id=str(session_id))
            if session.status == "scored"
            else None
        )
        if current is None or current["job_id"] != job.id:
            raise RuntimeError("session_not_submitted")
    score_job_lifecycle._persist_score_job_stage(job, "evaluating")
    oral_error = oral_requirements_error(session)
    if oral_error:
        raise RuntimeError(oral_error)

    instrument = require_instrument_snapshot(session.instrument_snapshot)
    from app.services.steps_scoring import resumed_steps_report
    from app.services.steps_checkpoint_store import original_job_event_boundaries
    from app.services.steps_checkpoint_binding import messages_at_boundary
    resumed_report = resumed_steps_report(job, session, attempt_index=int(instrument["attempt"]["index"]))
    boundaries = None if resumed_report else original_job_event_boundaries(job)
    full_stream = load_stream_slice(session_id, tenant_id=job.tenant_id)
    if boundaries is not None:
        boundary = boundaries[str(session_id)]
        full_stream = replace(full_stream, messages=messages_at_boundary(full_stream.events, full_stream.messages, boundary),
                              events=[event for event in full_stream.events if event["stream_position"] <= boundary])
    events = scoring_events(full_stream, session.policy)
    reviewer_key_text = reviewer_key_text_from_snapshot(instrument)
    rubric = rubric_from_snapshot(instrument)
    task_prompt = str(instrument["task_prompt"])
    frozen_task_family = instrument.get("task_family")
    if not isinstance(frozen_task_family, dict):
        raise InstrumentSnapshotError("session_instrument_snapshot_malformed:task_family")
    task_family_version = str(frozen_task_family["version"])
    template_id = score_template_id_from_snapshot(
        instrument,
        requested_template_id=job.request_payload.get("template_id"),
    )

    oral_bundle = build_oral_transcript_bundle(session_id)
    deliverable_text = _session_deliverable_text(session)
    oral_requirement = get_oral_defense_requirement(session)
    rubric = cast(Rubric, _rubric_with_oral_dimension(rubric, oral_weight=oral_requirement.weight))
    rubric_payload = rubric.model_dump(mode="json")
    projected_scoring_input = scoring_input(
        full_stream,
        session=session,
        task_prompt=task_prompt,
        memory_context=None,
        rubric=rubric_payload,
        task_family_version=task_family_version,
        deliverable_text=deliverable_text,
        oral_bundle=oral_bundle,
        candidate_response_sections=_candidate_response_sections(
            session,
            deliverable_text=deliverable_text,
            oral_bundle=oral_bundle,
        ),
    )

    # WS10 A3: invert the order — record a ``running`` score-run row FIRST,
    # pinning the input boundary at the max event stream position, then score,
    # then persist the result + report + run promotion as one
    # session-locked unit of work. A scoring failure marks the attempt
    # ``failed`` without displacing the last successful current result. Every
    # attempt records a run — there is no runless result.
    from app.services.score_run import (
        record_score_run,
        terminalize_orphan_score_runs,
    )

    # A crashed prior attempt of this job can leave a ``running`` orphan; fail it
    # before creating this attempt's run so it never leaks (its is_current is
    # already False, so this cannot displace the current result).
    terminalize_orphan_score_runs(tenant_id=job.tenant_id, job_id=job.id, before_attempt=job.attempt_count)

    resolved_rubric, assessment_template_id = _score_run_lineage(
        rubric=rubric,
        instrument_snapshot=instrument,
        template_id=template_id,
    )
    input_stream_position = max(
        (int(event["stream_position"]) for event in events if event.get("stream_position") is not None),
        default=None,
    )
    from app.services.steps_binding import session_version_label
    if resumed_report:
        score_run_id, boundaries = str(resumed_report.score_result.score_run_id), {}
    else:
        recorded = record_score_run(
            tenant_id=job.tenant_id,
            session_id=str(session_id),
            scorer_version=engine_sha,
            rubric=replace(resolved_rubric, version=session_version_label(instrument)),
            assessment_template_id=assessment_template_id,
            status="running",
            is_current=False,
            input_stream_position=input_stream_position,
            mode=mode,
            reviewer_key_present=reviewer_key_text is not None,
            job_id=job.id,
            job_attempt=job.attempt_count,
            job_claim=job, event_rows=full_stream.events,
        )
        score_run_id, boundaries = recorded["id"], recorded["event_boundaries"]

    return (
        ScoreJobInputs(
            session=session,
            mode=mode,
            full_stream=full_stream,
            events=events,
            rubric=rubric,
            projected=projected_scoring_input,
            task_family_version=task_family_version,
            event_boundaries=boundaries,
        ),
        ScoreAttempt(
            id=score_run_id,
            rubric_owner_tenant_id=resolved_rubric.owner_tenant_id,
            template_id=template_id,
            resumed_report=resumed_report,
        ),
    )
