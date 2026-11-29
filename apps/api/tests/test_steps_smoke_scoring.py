"""AIW_MODEL_PROVIDER=smoke scores steps_v1 through the live engine with fixed replies and no network call.

Synthetic data only. The steps fixture of test_steps_score_job builds the sessions.
"""

from __future__ import annotations

import contextvars
from datetime import timedelta
import socket
import threading
import time
from uuid import uuid4

import pytest
from app.core.config import get_settings
from app.db.session import SessionLocal
from app.models.events import EventLogModel
from app.models.workspace import CandidateWorkspaceMessageModel
from app.providers.llm_call_context import current_job_deadline, current_job_ownership_lost
from app.repositories.runtime import scoring_repository, session_repository
from app.services import score_job, steps_scoring, steps_transport
from app.services.assessment_bonus import STEPS_KEYS
from app.services.steps_smoke_transport import SMOKE_ROUTE, SmokeStepsTransport
from app.services.steps_transport import STEPS_JUDGE_ROUTE, StepsTransport
from scripts.build_recovery_day_unit import recovery_day_unit
from steps_unit import reference, with_sha
from test_score_results_columns import running_job
from test_steps_score_job import _calls, _debrief, _served, steps  # noqa: F401
from test_steps_transport import CONTEXT, ROUTE
from test_steps_transport_connect import catalog
from test_steps_unit_session import named_check


def on_job_thread(call):
    """``call`` in a copy of the context, with the job deadline and lease-loss event that the worker lease sets."""

    def job():
        current_job_deadline.set(time.monotonic() + 600)
        current_job_ownership_lost.set(threading.Event())
        return call()

    return contextvars.copy_context().run(job)


def no_network(monkeypatch):
    """Record and refuse every socket connect and gateway catalog read."""
    network = []

    def refuse(target):
        network.append(target)
        raise AssertionError("network call")

    monkeypatch.setattr(socket.socket, "connect", lambda _sock, address: refuse(address))
    monkeypatch.setattr(steps_transport, "get_model_catalog_snapshot", lambda: refuse("model catalog"))
    return network


def follow_up_before_submit(session_id):
    """Add a synthetic post-AI candidate act inside the submitted packet boundary."""
    with SessionLocal.begin() as db:
        submitted = db.query(EventLogModel).filter_by(session_id=str(session_id), event_type="session_submitted").one()
        original = db.query(CandidateWorkspaceMessageModel).filter_by(session_id=str(session_id), role="candidate").one()
        position, message_id = submitted.stream_position, str(uuid4())
        submitted.stream_position += 1
        db.flush()
        at = submitted.occurred_at - timedelta(seconds=1)
        common = dict(tenant_id="tenant_a", session_id=str(session_id), created_at=at)
        db.add(CandidateWorkspaceMessageModel(
            **common, message_id=message_id, role="candidate", body=original.body,
            metadata_json={}, seq=3, created_by_actor="candidate",
        ))
        db.add(EventLogModel(
            **common, id=str(uuid4()), stream_position=position, occurred_at=at,
            event_type="workspace_message_appended", payload={"message_id": message_id},
            schema_version="0.3", actor="candidate", producer="candidate_workspace",
            trust_class="client_observed", producer_event_id=message_id,
        ))


@pytest.mark.parametrize("label", [None, "recovery_day_v1", "recovery_day_v3"])
def test_smoke_scoring_makes_no_network_call_and_serves_a_complete_report(steps, monkeypatch, label):  # noqa: F811
    unit = with_sha(recovery_day_unit(label)) if label is not None else None
    pair = steps("ai_feedback", unit, reference(unit) if unit else None)
    follow_up_before_submit(pair["t1"])
    # The fixture replaces the transport; this test runs the real one.
    monkeypatch.setattr(steps_scoring, "open_steps_transport", steps_transport.open_steps_transport)
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    network = no_network(monkeypatch)
    on_job_thread(lambda: score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"]))))
    assert network == []
    assert session_repository.get_session(pair["t1"]).status == "scored" and _calls(pair["t1"]) == []
    score = scoring_repository.get_report(pair["t1"]).score_result
    assert score.rubric_version == (label or "recovery_day_v1")
    assert score.model_id == score.session_record.pins.model_route == SMOKE_ROUTE
    debrief = _served(pair["t1"])[1]["debrief"]
    assert debrief["card_check"] == {"status": "ok"}
    sections = debrief["fluency_sections"]
    assert [section["key"] for section in sections] == list(STEPS_KEYS)
    assert all(section["score_out_of_5"] in range(1, 6) and section["did_well"] + section["improve"]
               for section in sections)
    assert _debrief(pair["t1"]).overall_score_out_of_5 == debrief["overall_score_out_of_5"]


def test_litellm_opens_the_gateway_transport_and_smoke_reads_no_gateway_setting(monkeypatch):
    def open_transport():
        return on_job_thread(lambda: steps_transport.open_steps_transport(context=CONTEXT))

    reads = []
    monkeypatch.setattr(get_settings(), "model_provider", "litellm")
    monkeypatch.setattr(steps_transport, "get_model_catalog_snapshot", lambda: reads.append(1) or catalog(ROUTE))
    gateway = open_transport()
    assert type(gateway) is StepsTransport and gateway.route == STEPS_JUDGE_ROUTE == ROUTE and reads == [1]
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    monkeypatch.setattr(get_settings(), "litellm_base_url", None)
    network = no_network(monkeypatch)
    smoke = open_transport()
    assert type(smoke) is SmokeStepsTransport and smoke.route == SMOKE_ROUTE and network == []
    # Smoke keeps the job-thread rule of the gateway transport.
    with pytest.raises(RuntimeError, match="^steps_transport_job_context_missing$"):
        steps_transport.open_steps_transport(context=CONTEXT)


def test_production_mode_refuses_smoke_scoring(steps, monkeypatch):  # noqa: F811
    pair = steps()
    monkeypatch.setattr(steps_scoring, "open_steps_transport", steps_transport.open_steps_transport)
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    monkeypatch.setattr(get_settings(), "runtime_env", "production")
    network = no_network(monkeypatch)
    job = running_job(session_repository.get_session(pair["t1"]))
    with pytest.raises(RuntimeError, match="^provider_smoke_production_refused$"):
        on_job_thread(lambda: score_job._handle_score_session(job))
    assert network == [] and session_repository.get_session(pair["t1"]).status != "scored"
    monkeypatch.setattr(get_settings(), "runtime_env", "prod")
    with pytest.raises(RuntimeError, match="^provider_smoke_production_refused$"):
        on_job_thread(lambda: steps_transport.open_steps_transport(context=CONTEXT))
    assert network == []


@pytest.mark.parametrize("body, quote", [("ok", None), ("www.example.com/plan", "www"), ("Draft the plan.", "Draft")])
def test_a_smoke_card_quotes_a_span_that_card_writer_b_accepts(steps, body, quote):  # noqa: F811
    """dil_1 and dil_9 cite the person message. Card writer B refuses a quote under 3 characters or with a URL."""
    steps.answers["steps_judge"] = named_check
    pair = steps()
    with SessionLocal.begin() as db:
        db.query(CandidateWorkspaceMessageModel).filter_by(session_id=str(pair["t1"]), role="candidate").one().body = body
    score_job._handle_score_session(running_job(session_repository.get_session(pair["t1"])))
    debrief = _served(pair["t1"])[1]["debrief"]
    [section] = [row for row in debrief["fluency_sections"] if row["key"] == "diligence"]
    assert debrief["card_check"] == {"status": "ok"}
    assert [(line["line_id"], line["quote"]) for line in section["did_well"]] == [("dil_9", quote), ("dil_1", quote)]
