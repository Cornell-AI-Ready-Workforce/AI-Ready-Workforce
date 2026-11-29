"""Projection results from the event stream and authoritative inputs.

Rebuild the report and evidence view after clearing their caches and check
that the caches stay empty. Identical inputs give the same scoring input,
progress, and employer view apart from the view timestamp. Check the expected
output of all five projections and verify that progress leaves the stream
unchanged. A missing session or a score result from another session raises
an error.
"""

from __future__ import annotations
from workspace_helpers import seed_legacy_workspace_changeset, set_legacy_changeset_status

import copy
from uuid import UUID, uuid4

import pytest

from helpers import (
    append_test_scoring_events,
    create_frozen_session,
    persist_scored_result,
    steps_score,
)
from app.schemas.contracts import Interpretation, InterpretationRequest, Report, ScoreResult
from app.services.candidate_workspace import workspace_service
from app.services.interpretation_views import create_interpretation_view
from app.repositories.runtime import scoring_repository, session_repository
from app.repositories.store import store
from session_fixture_writes import save_session_in_status


# --- setup helpers (existing APIs only; validate on the current tree) --------


def _count(model) -> int:
    from sqlalchemy import func, select

    from app.db.session import SessionLocal

    with SessionLocal() as db:
        return int(db.execute(select(func.count()).select_from(model)).scalar() or 0)


def _strip(payload: dict, paths: set[tuple[str, ...]]) -> dict:
    """Return a deep copy with each dotted path set to None (drops the volatile set)."""
    out = copy.deepcopy(payload)
    for path in paths:
        node = out
        for key in path[:-1]:
            node = node.get(key) if isinstance(node, dict) else None
            if node is None:
                break
        if isinstance(node, dict) and path[-1] in node:
            node[path[-1]] = None
    return out


def _session_with_stream(*, status: str = "scored", final_response: str | None = None) -> str:
    """A persisted session + a controlled event stream (2 sql runs + 1 sql error).

    The stream makes ``_metric`` derive ``query_attempt_count == 3`` and
    ``query_error_rate == 0.333`` — the golden for ``scoring_input``.
    """
    session = create_frozen_session(
        candidate_id="candidate_1",
        status=status,
        final_response=final_response
        or "Verified totals against source rows before recommending the fix.",
        policy={"raw_content_opt_in": True},
    )
    session_id = str(session.id)
    append_test_scoring_events(
        session_id,
        [
            {"event_type": "sql_query_run", "payload": {"runtime_ms": 10}},
            {"event_type": "sql_query_run", "payload": {"runtime_ms": 12}},
            {"event_type": "sql_query_error", "payload": {}},
        ],
        producer="execution_runtime",
    )
    return session_id


KNOWN_LEVELS = {"description": 4, "delegation": 4, "discernment": 3, "diligence": 4}
KNOWN_DIMENSION_SCORES = {"description": 0.8, "delegation": 0.8, "discernment": 0.6, "diligence": 0.8}


def _persist_known_score(session_id: str) -> ScoreResult:
    """Persist a servable score + report with inline-known values for goldens."""
    score = steps_score(UUID(session_id), levels=KNOWN_LEVELS)
    report = Report(
        session_id=UUID(session_id),
        score_result=score,
        interpretation=Interpretation(summary="Verification was solid; totals reconciled to source."),
    )
    return persist_scored_result(session_id, score, report=report)


def _update_operation(artifact: dict, content: str) -> dict:
    return {
        "operation_type": "update_artifact",
        "target_artifact_id": artifact["artifact_id"],
        "target_artifact_type": artifact["artifact_type"],
        "base_revision_id": artifact["latest_revision_id"],
        "operation_payload": {"content": content, "metadata": {"source": "test"}},
        "before_preview": str(artifact["latest_revision"]["content"]),
        "after_preview": content,
        "summary": "revise",
    }


def _workspace_session_all_done() -> str:
    """A session whose stream implies collaborate=done, review=done, submit=done."""
    session = create_frozen_session(
        candidate_id="candidate_1",
        policy={"assistant_mode": "assessment_ai_assisted"},
    )
    sid = str(session.id)
    workspace_service.append_message(
        session_id=sid, role="candidate", body="Starting now.", created_by_actor="candidate"
    )
    artifact = workspace_service.create_artifact(
        session_id=sid, artifact_type="report", title="Memo", content="Before", created_by_actor="candidate"
    )
    changeset = seed_legacy_workspace_changeset(
        session_id=sid, summary="Revise", rationale="Tighten.", operations=[_update_operation(artifact, "After")]
    )
    set_legacy_changeset_status(changeset["changeset_id"], "denied")
    session.status = "submitted"
    save_session_in_status(session)
    return sid


# --- report_summary -> reports cache ----------------------------------------


def test_report_summary_rebuilds_and_matches_golden(client) -> None:
    session_id = _session_with_stream()
    saved = _persist_known_score(session_id)
    session_obj = session_repository.get_session(session_id)
    cached = scoring_repository.get_report(UUID(session_id))

    from app.projections import load_stream_slice, report_summary

    stream = load_stream_slice(session_id, tenant_id="tenant_a")

    # Clear the cache to prove the projector can rebuild from its inputs.
    from app.models.entities import ReportModel

    store.reports.clear()
    assert _count(ReportModel) == 0

    rebuilt = report_summary(
        stream, session=session_obj, score_result=saved, interpretation=cached.interpretation
    )

    # No writes: the projector never materializes the cache itself.
    assert _count(ReportModel) == 0

    volatile = {("score_result", "id"), ("score_result", "scored_at")}
    assert _strip(rebuilt.model_dump(mode="json"), volatile) == _strip(cached.model_dump(mode="json"), volatile)

    # Golden output.
    assert rebuilt.session_id == UUID(session_id)
    assert rebuilt.score_result.overall_score == 0.75
    assert rebuilt.score_result.dimension_scores == KNOWN_DIMENSION_SCORES
    assert rebuilt.interpretation.summary == "Verification was solid; totals reconciled to source."


# --- evidence_view -> interpretation_views cache ----------------------------


def test_evidence_view_rebuilds_and_matches_golden(client) -> None:
    session_id = _session_with_stream()
    saved = _persist_known_score(session_id)
    session_obj = session_repository.get_session(session_id)
    request = InterpretationRequest(focus_dimensions=list(KNOWN_LEVELS))
    created = create_interpretation_view(UUID(session_id), request, tenant_id="tenant_a")

    from app.projections import evidence_view, load_stream_slice

    stream = load_stream_slice(session_id, tenant_id="tenant_a")

    from app.models.entities import InterpretationViewModel

    store.interpretation_views.clear()
    assert _count(InterpretationViewModel) == 0

    rebuilt = evidence_view(stream, session=session_obj, score_result=saved, request=request)

    assert _count(InterpretationViewModel) == 0  # no writes

    volatile = {("view_id",), ("created_at",)}
    assert _strip(rebuilt.model_dump(mode="json"), volatile) == _strip(created.model_dump(mode="json"), volatile)

    # Golden output.
    assert rebuilt.session_id == UUID(session_id)
    assert rebuilt.breakdown["dimension_scores"] == KNOWN_DIMENSION_SCORES
    assert rebuilt.scoring_version_lock.scorer_version == saved.scorer_version
    assert rebuilt.caveats  # interpretive caveats are retained


# --- scoring_input (feeds the scorer; not cached) ---------------------------


def test_scoring_input_is_pure_and_matches_golden(client) -> None:
    session_id = _session_with_stream(status="submitted")
    session_obj = session_repository.get_session(session_id)

    from app.projections import load_stream_slice, scoring_input

    stream = load_stream_slice(session_id, tenant_id="tenant_a")

    kwargs = dict(
        task_prompt="Reconcile the KPI deltas.",
        memory_context=None,
        rubric=None,
        task_family_version="v1",
    )
    first = scoring_input(stream, session=session_obj, **kwargs)
    second = scoring_input(stream, session=session_obj, **kwargs)

    # Pure: identical inputs -> identical output.
    assert first == second

    # Golden: objective metrics are the pure event derivation (scoring._metric).
    assert first.objective_metrics["query_attempt_count"] == 3
    assert first.objective_metrics["query_error_rate"] == 0.333
    assert first.objective_metrics["ai_prompt_count"] == 0
    assert "Verified totals against source rows" in first.score_input
    assert first.task_prompt == "Reconcile the KPI deltas."
    assert first.task_family_version == "v1"


# --- session_progress (not persisted; B5 makes it a projection) -------------


def test_session_progress_is_pure_and_matches_golden(client) -> None:
    session_id = _workspace_session_all_done()
    session_obj = session_repository.get_session(session_id)

    from app.projections import load_stream_slice, session_progress

    stream = load_stream_slice(session_id, tenant_id="tenant_a")

    events_before = len(session_repository.list_events(session_id))
    first = session_progress(stream, session=session_obj, flow_config=None)
    second = session_progress(stream, session=session_obj, flow_config=None)

    assert first == second  # pure
    assert len(session_repository.list_events(session_id)) == events_before  # no writes

    assert first == []


# --- employer_session_view -> employer_session_views cache ------------------


def test_employer_session_view_is_pure_and_matches_golden(client) -> None:
    session_id = _session_with_stream()
    saved = _persist_known_score(session_id)
    session_obj = session_repository.get_session(session_id)

    from app.projections import employer_session_view, load_stream_slice

    stream = load_stream_slice(session_id, tenant_id="tenant_a")

    first = employer_session_view(
        stream, session=session_obj, score_result=saved, review_status="awaiting_review", participant=None
    )
    second = employer_session_view(
        stream, session=session_obj, score_result=saved, review_status="awaiting_review", participant=None
    )

    volatile = {("last_scored_at",)}
    assert _strip(first.model_dump(mode="json"), volatile) == _strip(second.model_dump(mode="json"), volatile)

    # Golden output.
    assert first.session_id == UUID(session_id)
    assert first.candidate_id == "candidate_1"
    assert first.candidate_label == "Identity unavailable"
    assert first.report_available is True
    assert first.score == 75  # round(0.75 * 100)
    assert first.review_status == "awaiting_review"
    assert first.needs_human_review is False


def test_employer_session_view_requires_explicit_identity_resolution(client) -> None:
    session_id = _session_with_stream()
    session_obj = session_repository.get_session(session_id)

    from app.projections import employer_session_view, load_stream_slice

    rebuilt = employer_session_view(
        load_stream_slice(session_id, tenant_id="tenant_a"),
        session=session_obj,
        score_result=None,
        review_status="awaiting_review",
        participant={
            "participant_label": "Real Name",
            "participant_email": "r@example.test",
        },
    )

    assert rebuilt.candidate_label == "Identity unavailable"
    assert rebuilt.candidate_email is None


# --- fail-closed (rule 6): no silent empty-projection defaults --------------


def test_load_stream_slice_fails_closed_on_absent_session(client) -> None:
    from app.projections import StreamSliceError, load_stream_slice

    with pytest.raises(StreamSliceError):
        load_stream_slice(str(uuid4()), tenant_id="tenant_a")


def test_report_summary_fails_closed_on_cross_session_score(client) -> None:
    session_id = _session_with_stream()
    saved = _persist_known_score(session_id)
    session_obj = session_repository.get_session(session_id)

    from app.projections import StreamSliceError, load_stream_slice, report_summary

    stream = load_stream_slice(session_id, tenant_id="tenant_a")
    foreign = saved.model_copy(update={"session_id": uuid4()})

    with pytest.raises(StreamSliceError):
        report_summary(
            stream, session=session_obj, score_result=foreign, interpretation=Interpretation(summary="x")
        )
