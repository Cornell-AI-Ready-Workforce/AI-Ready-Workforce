"""The real steps engine must drive the replay seam and both persistence milestones."""
import pytest

from app.core.config import get_settings
from app.repositories.runtime import session_repository
from app.services import score_job, score_job_evaluation, steps_scoring, steps_transport
from app.services.steps_smoke_transport import SmokeStepsTransport
from scripts.scale_replay import ReplayBench, draw_delay, install_steps_replay
from scripts.scale_replay_inputs import DEFAULT_DISTRIBUTION
from test_score_results_columns import running_job
from test_steps_score_job import _calls, _served, steps  # noqa: F401
from test_steps_smoke_scoring import on_job_thread


@pytest.mark.postgres
def test_real_engine_drives_installed_replay_boundary_and_milestones(steps, monkeypatch):  # noqa: F811
    pair = steps()
    for module, names in ((steps_scoring, ("_observe_call", "serve_steps_feedback")),
                          (score_job_evaluation, ("persist_score_report",)), (SmokeStepsTransport, ("send",))):
        for name in names:
            monkeypatch.setattr(module, name, getattr(module, name))
    monkeypatch.setattr(steps_scoring, "open_steps_transport", steps_transport.open_steps_transport)
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    distributions = {kind: dict(DEFAULT_DISTRIBUTION) for kind in ("judge", "card")}
    events, sleeps = [], []
    bench = ReplayBench(seed=406, distributions=distributions, emit=events.append, sleep=sleeps.append)
    install_steps_replay(bench)
    job = running_job(session_repository.get_session(pair["t1"]))
    bench.start(job, replay_target="synthetic-target", queue_wait_ms=0, age_ms=0)
    on_job_thread(lambda: score_job._handle_score_session(job))
    bench.finish(job.id, succeeded=True)
    record = events[-1]
    assert record["event"] == "scale_score_job" and record["succeeded"]
    initial = [call for call in record["calls"] if call["stage"] == "initial"]
    assert {(call["dimension"], call["kind"]) for call in initial} == {
        (dimension, kind) for dimension in steps_transport.JUDGE_DIMENSIONS for kind in ("judge", "card")}
    review, = [call for call in record["calls"] if call["stage"] == "review"]
    assert (review["dimension"], review["kind"]) == ("review", "card")
    assert max(call["end_ms"] for call in initial) <= review["start_ms"]
    assert len(record["calls"]) == len(sleeps) == 9
    for call in record["calls"]:
        assert call["delay_seconds"] == draw_delay(406, "synthetic-target", call["dimension"], call["kind"],
                                                   call["stage"], distributions[call["kind"]])
    assert sorted(sleeps) == sorted(call["delay_seconds"] for call in record["calls"])
    assert record["score_stored_ms"] is not None and record["feedback_served_ms"] is not None
    assert max(call["end_ms"] for call in record["calls"]) <= record["score_stored_ms"]
    assert record["score_stored_ms"] <= record["feedback_served_ms"] <= record["finished_ms"]
    assert session_repository.get_session(pair["t1"]).status == "scored"
    assert _served(pair["t1"])[1]["debrief"]["card_check"] == {"status": "ok"}
    assert _calls(pair["t1"]) == []
