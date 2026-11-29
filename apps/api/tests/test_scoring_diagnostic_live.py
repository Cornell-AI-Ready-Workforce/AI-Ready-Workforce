"""Explicit synthetic experiments; default collection never calls a live model."""

import logging
import os
import subprocess
import threading
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest
from aiw_scoring.engine_request import build_messages
from aiw_scoring.engine_runner import DimensionRequest, run_dimension
from aiw_scoring.engine_score import check_facts, check_scorer, derive_cell, facts_overlay, prepare_session
from aiw_scoring.engine_api import session_dimension_order, unit_pins
from aiw_scoring.prompts import generate_prompts
from dotenv import dotenv_values

from app.core.config import get_settings
from app.core.security import UserContext
from app.db.session import SessionLocal
from app.models.jobs import JobRunModel
from app.providers.llm_call_context import LLMCallContext, current_job_deadline, current_job_ownership_lost, current_llm_progress
from app.repositories.runtime import session_repository
from app.services import jobs, steps_judging, steps_scoring
from app.services.feedback_instances import first_served_feedback
from app.services.score_submission import ensure_live_score_job_for_session
from app.services.steps_binding import resolve_session_binding
from app.services.steps_records import steps_packet_inputs
from app.services.steps_transport import STEPS_JUDGE_ROUTE, StepsTransport
from scripts.scoring_diagnostics.decisions import capture_decision, replay_decision
from scripts.scoring_diagnostics.observation import Journal, ObservedTransport, digest, encode, record_verdict
from scoring_diagnostic_fixture import import_case, reset_submission, submit_frozen

ROOT = Path(__file__).resolve().parents[3]
pytestmark = pytest.mark.skipif(not os.environ.get("AIW_DIAGNOSTIC_OUT"), reason="explicit synthetic diagnostic only")


@pytest.fixture
def experiment(monkeypatch):
    if os.environ.get("PYTEST_ADDOPTS") or "--showlocals" in __import__("sys").argv:
        raise RuntimeError("diagnostic_verbose_trace_refused")
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    mode = os.environ["AIW_DIAGNOSTIC_MODE"]
    assert mode in {"smoke", "production", "stream"}
    fixture = Path(os.environ["AIW_DIAGNOSTIC_CASE"])
    assert digest(fixture.read_bytes()) == os.environ["AIW_DIAGNOSTIC_CASE_SHA256"]
    if mode != "smoke":
        assert os.environ.get("AIW_DIAGNOSTIC_LAUNCH") == sha, "launch must name current source commit"
        values = dotenv_values(os.environ["AIW_DIAGNOSTIC_GATEWAY_ENV"])
        assert all(values.get(key) for key in ("AIW_LITELLM_BASE_URL", "AIW_LITELLM_API_KEY"))
        for field in ("litellm_base_url", "litellm_api_key"):
            monkeypatch.setattr(get_settings(), field, values["AIW_" + field.upper()])
        del values
    for name in ("httpx", "httpcore", "openai", "litellm", "LiteLLM", "urllib3"):
        logging.getLogger(name).setLevel(logging.WARNING)
    monkeypatch.setattr(get_settings(), "model_provider", "smoke" if mode == "smoke" else "litellm")
    monkeypatch.setattr(get_settings(), "git_sha", sha)
    journal = Journal(os.environ["AIW_DIAGNOSTIC_OUT"])
    try:
        paths = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--",
            "apps/api/app", "packages/aiw-scoring/src", "apps/api/scripts/scoring_diagnostics",
            "apps/api/tests/test_scoring_diagnostic_live.py", "apps/api/tests/scoring_diagnostic_fixture.py",
            "apps/api/tests/scoring_diagnostic_smoke.py"],
            cwd=ROOT, text=True).splitlines()
        sources = {name: digest((ROOT / name).read_bytes()) for name in sorted(set(paths))}
        journal.append("setup", code_sha=sha, source_files=sources, source_sha256=digest(encode(sources)),
                       fixture_sha256=digest(fixture.read_bytes()), mode=mode,
                       uv_lock_sha256=digest((ROOT / "uv.lock").read_bytes()),
                       job_max_runtime_seconds=get_settings().worker_job_max_runtime_seconds,
                       limits=["synthetic case", "no browser or production queue measurement"])
        sid, case = import_case(fixture)
        assert case.get("representative") is True
        yield sid, mode, journal
    except BaseException as exc:
        journal.append("experiment_raised", error_class=type(exc).__name__)
        raise
    finally:
        journal.close()


def transport(mode, journal, context, *, deadline, ownership_lost):
    if mode == "smoke":
        from app.services.steps_smoke_transport import SmokeStepsTransport
        inner = SmokeStepsTransport(context.purpose)
        if context.purpose == "steps_judge":
            from scoring_diagnostic_smoke import fixture_judge_answer
            inner._answer = fixture_judge_answer
    else:
        owner = StepsTransport
        if mode == "stream" and context.purpose == "steps_judge":
            from scripts.scoring_diagnostics.streaming import StreamingStepsTransport
            owner = StreamingStepsTransport
        inner = owner(base_url=get_settings().litellm_base_url, api_key=get_settings().litellm_api_key,
                      deadline=deadline, ownership_lost=ownership_lost, context=context, progress=current_llm_progress.get())
    return ObservedTransport(inner, journal)


def inputs(sid, journal):
    session = session_repository.get_session(sid)
    records, task1 = steps_packet_inputs(tenant_id=session.tenant_id, session_id=str(sid))
    resolved = resolve_session_binding(session.instrument_snapshot)
    facts = check_facts(resolved.rubric, records.task, resolved.facts[records.task], facts_overlay(resolved.rubric.binding))
    prepared = prepare_session(records, rubric=resolved.rubric, effective=facts,
                               dimension_order=session_dimension_order(str(sid)), task1=task1)
    journal.append("inputs", pins=unit_pins(resolved), packet_sha256=digest(prepared.packet.text.encode()),
                   context_sha256=digest(encode(prepared.context)), facts_sha256=digest(encode(facts)))
    return session, resolved, prepared, facts


def test_dimension_repeats(experiment):
    sid, mode, journal = experiment
    session, resolved, prepared, facts = inputs(sid, journal)
    dim = os.environ.get("AIW_DIAGNOSTIC_DIMENSION", "delegation")
    assert dim in {"delegation", "diligence"}
    repeats = int(os.environ.get("AIW_DIAGNOSTIC_REPEATS", "5"))
    assert 1 <= repeats <= 5
    request = DimensionRequest(dim, STEPS_JUDGE_ROUTE, steps_scoring.JUDGE_EFFORT, facts,
                               prepared.context, check_scorer(resolved.rubric))
    messages = build_messages(resolved.rubric, dim, facts, prepared.packet.text)
    schema = generate_prompts(resolved.rubric, facts).schemas[dim]
    completed = 0
    for index in range(repeats):
        started = time.monotonic()
        journal.append("repeat_start", repeat=index + 1, dimension=dim)
        wire = transport(mode, journal, LLMCallContext(tenant_id=session.tenant_id, purpose="steps_judge"),
                         deadline=started + get_settings().worker_job_max_runtime_seconds,
                         ownership_lost=threading.Event())
        try:
            result = run_dimension(request, messages, schema, wire, sleep=wire.sleep, budget=None,
                                   record=lambda row: record_verdict(journal, row))
            if result.answer is not None:
                cell = derive_cell(resolved.rubric, dim, result.answer, facts, prepared.context)
                decision = capture_decision(dim, cell, rubric=resolved.rubric, prepared=prepared, facts=facts)
                replay = replay_decision(decision, rubric=resolved.rubric)
                journal.append("decision", repeat=index + 1, decision=decision, replay=replay)
                assert replay["matches"]
                completed += 1
            journal.append("repeat_end", repeat=index + 1, accepted=result.answer is not None,
                           failure=result.failure, elapsed=time.monotonic() - started, calls=len(wire.records()))
        except Exception as exc:
            journal.append("repeat_end", repeat=index + 1, accepted=False, error_class=type(exc).__name__,
                           elapsed=time.monotonic() - started, calls=len(wire.records()))
    journal.append("repeats_end", requested=repeats, completed=completed, failed=repeats - completed)
    assert completed == repeats, "diagnostic includes failed repeats"


def test_full_job(experiment, monkeypatch):
    from aiw_scoring import engine_score
    sid, mode, journal = experiment
    submitted = reset_submission(sid)
    accepted_decisions = []
    real_score = steps_judging.score_session
    real_dimension = engine_score.run_dimension
    real_account = steps_scoring._record_calls

    def dimension(*args, **kwargs):
        original_record = kwargs.get("record")
        def record(row):
            record_verdict(journal, row)
            if original_record is not None:
                original_record(row)
        return real_dimension(*args, **{**kwargs, "record": record})

    def account(context, wire, effort, rows):
        if context.purpose == "steps_cards":
            for row in rows:
                record_verdict(journal, row)
        return real_account(context, wire, effort, rows)

    monkeypatch.setattr(engine_score, "run_dimension", dimension)
    monkeypatch.setattr(steps_scoring, "_record_calls", account)

    def score(*args, **kwargs):
        original = kwargs["on_validated"]
        def accepted(dim, cell):
            decision = capture_decision(dim, cell, rubric=kwargs["rubric"], prepared=kwargs["prepared"], facts=kwargs["facts"])
            replay = replay_decision(decision, rubric=kwargs["rubric"])
            journal.append("decision", decision=decision, replay=replay)
            assert replay["matches"]
            accepted_decisions.append(decision)
            original(dim, cell)
        kwargs["on_validated"] = accepted
        journal.append("judges_start", restored=list(kwargs.get("restored", {})),
                       packet_sha256=digest(kwargs["prepared"].packet.text.encode()),
                       context_sha256=digest(encode(kwargs["prepared"].context)))
        scored = real_score(*args, **kwargs)
        journal.append("judges_end", accepted=[dim for dim, cell in scored.cells.items() if cell is not None])
        return scored

    monkeypatch.setattr(steps_judging, "score_session", score)
    def open_transport(*, context):
        return transport(mode, journal, context, deadline=current_job_deadline.get(),
                         ownership_lost=current_job_ownership_lost.get())
    monkeypatch.setattr(steps_scoring, "open_steps_transport", open_transport)
    journal.append("submit_start")
    started = time.monotonic()
    status, cards_ok, failure = None, False, None
    try:
        session = submit_frozen(sid, submitted)
        job = ensure_live_score_job_for_session(session=session, user=UserContext(
            role="candidate", user_id=session.candidate_id, organization_id=session.tenant_id, org_slug=session.tenant_id))
        journal.append("enqueued")
        for _ in range(get_settings().worker_max_attempts_default):
            with SessionLocal() as db:
                scheduled = db.get(JobRunModel, str(job.job_id)).next_attempt_at
            if scheduled:
                time.sleep(max(0, (scheduled - datetime.now(UTC)).total_seconds()))
            assert jobs.process_jobs_once(worker_id="scoring-diagnostic")
            with SessionLocal() as db:
                row = db.get(JobRunModel, str(job.job_id))
                status = row.status
                journal.append("job_attempt", attempt=row.attempt_count, status=status, error_code=row.error_code)
            if status in {"completed", "failed_permanent"}:
                break
        served = first_served_feedback(tenant_id=session.tenant_id, session_id=sid)
        debrief = served[1]["debrief"] if served is not None else {}
        sections = debrief.get("fluency_sections", [])
        cards_ok = (debrief.get("card_check", {}).get("status") in {"ok", "rewritten"}
                    and len(sections) == 4
                    and {row["key"] for row in sections} == {"delegation", "description", "discernment", "diligence"})
    except BaseException as exc:
        failure = type(exc).__name__
        raise
    finally:
        elapsed = time.monotonic() - started
        journal.append("full_job_end", status=status, cards_ok=cards_ok, elapsed=elapsed, error_class=failure,
                       target_180_met=status == "completed" and cards_ok and elapsed <= 180,
                       target_240_met=status == "completed" and cards_ok and elapsed <= 240,
                       captured_dimensions=dict(Counter(row["dimension"] for row in accepted_decisions)))
    assert status == "completed" and cards_ok
