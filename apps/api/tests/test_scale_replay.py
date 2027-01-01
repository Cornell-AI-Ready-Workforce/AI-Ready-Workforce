"""Replay math and reports run without the PostgreSQL test harness."""
import json
from types import SimpleNamespace

import pytest

from scripts.scale_replay import ReplayBench, draw_delay, structural_floors
from scripts.scale_replay_inputs import DEFAULT_DISTRIBUTION
from scripts.scale_replay_report import replay_report


DISTRIBUTIONS = {kind: dict(DEFAULT_DISTRIBUTION) for kind in ("judge", "card")}
TARGET = "scale-0:arrival-0:task-1"


def test_draws_do_not_depend_on_call_order_or_threads():
    from concurrent.futures import ThreadPoolExecutor
    identities = [(dimension, kind, stage) for dimension in ("description", "diligence")
                  for kind in DISTRIBUTIONS for stage in ("initial", "repair", "fresh", "rewrite")]

    def draw(identity):
        dimension, kind, stage = identity
        return draw_delay(406, TARGET, dimension, kind, stage, DISTRIBUTIONS[kind])

    expected = {key: draw(key) for key in identities}
    with ThreadPoolExecutor(max_workers=4) as pool:
        reverse = dict(zip(reversed(identities), pool.map(draw, reversed(identities))))
    assert reverse == expected
    assert len(set(expected.values())) == len(identities)
    assert all(0 < delay <= 175 for delay in expected.values())
    assert draw_delay(407, TARGET, *identities[0], DEFAULT_DISTRIBUTION) != expected[identities[0]]
    assert draw_delay(406, "other", *identities[0], DEFAULT_DISTRIBUTION) != expected[identities[0]]


def test_boundary_waits_for_each_stage_and_preserves_smoke_replies():
    from app.services.steps_smoke_transport import SmokeStepsTransport
    clock, sleeps, events = [10.0], [], []

    def sleep(delay):
        sleeps.append(delay)
        clock[0] += delay

    distributions = {"judge": {"median": 2, "p95": 2, "cap": 2},
                     "card": {"median": 3, "p95": 3, "cap": 3}}
    bench = ReplayBench(seed=406, distributions=distributions, emit=events.append,
                        monotonic=lambda: clock[0], sleep=sleep)
    job = SimpleNamespace(id="job", target_id="session", attempt_count=1)
    bench.start(job, replay_target=TARGET, queue_wait_ms=500, age_ms=500)
    judge = SmokeStepsTransport("steps_judge")
    original = SmokeStepsTransport.send
    for stage in ("initial", "repair", "fresh"):
        context = SimpleNamespace(job_id="job", purpose="steps_judge")
        bench.observe(context, "description", stage, stage)
        body = json.dumps({"metadata": {"nonce": stage}, "response_format": {
            "json_schema": {"schema": {"type": "object", "properties": {"acts": {"type": "array"}}}}}}).encode()
        assert bench.send(original, judge, body) == original(judge, body)
    card = SmokeStepsTransport("steps_cards")
    for stage in ("initial", "rewrite"):
        bench.observe(SimpleNamespace(job_id="job", purpose="steps_cards"), "description", stage, "card-" + stage)
        evidence = dict(acts=[], steps=[], did_well_steps=[], next_step=None)
        body = json.dumps({"metadata": {"nonce": "card-" + stage},
            "response_format": {"json_schema": {"name": "feedback_assistant_cards"}}, "messages": [{}, {
            "content": "\n## Evidence\n" + json.dumps(evidence) + "\n## Task\n"}]}).encode()
        assert bench.send(original, card, body) == original(card, body)
    assert sleeps == [2, 2, 2, 3, 3]
    bench.mark("job", "score_stored")
    clock[0] += .1
    bench.mark("job", "feedback_served")
    bench.finish("job", succeeded=True)
    record = events[-1]
    assert record["event"] == "scale_score_job"
    assert len(record["calls"]) == 5
    assert record["score_stored_ms"] == pytest.approx(12000)
    assert record["feedback_served_ms"] == pytest.approx(12100)
    assert record["queue_wait_ms"] == 500


def test_boundary_refuses_unobserved_calls_instead_of_skipping_delay():
    bench = ReplayBench(seed=406, distributions=DISTRIBUTIONS)
    with pytest.raises(RuntimeError, match="scale_call_context_missing"):
        bench.send(lambda *_: None, None, b'{"metadata":{"nonce":"unknown"}}')


def calls():
    return [
        dict(dimension="description", kind="judge", stage="initial", delay_seconds=9, start_ms=100, end_ms=9100),
        dict(dimension="diligence", kind="judge", stage="initial", delay_seconds=1, start_ms=100, end_ms=1100),
        dict(dimension="description", kind="card", stage="initial", delay_seconds=1, start_ms=9200, end_ms=10200),
        dict(dimension="diligence", kind="card", stage="initial", delay_seconds=9, start_ms=9200, end_ms=18200),
    ]


def job_event(**changes):
    return {"event": "scale_score_job", "seed": 406, "job_id": "job", "target_id": "random-session",
            "replay_target": TARGET, "attempt": 1, "succeeded": True, "queue_wait_ms": 500,
            "age_ms": 500, "calls": calls(), "score_stored_ms": 18400, "feedback_served_ms": 18500,
            "finished_ms": 18600, **changes}


def report(events=None):
    return replay_report([job_event()] if events is None else events,
                         seed=406, workload={"participants": 1, "manifest_sha256": "abc"},
                         distributions=DISTRIBUTIONS)


def test_floors_sum_all_stages_within_each_dimension():
    rows = calls()
    assert structural_floors(rows) == {"barrier_ms": 18000, "per_dimension_ms": 10000}
    rows.append(dict(dimension="description", kind="judge", stage="repair", delay_seconds=2))
    assert structural_floors(rows) == {"barrier_ms": 20000, "per_dimension_ms": 12000}


def test_review_and_its_retry_follow_the_slowest_writer_in_both_schedules():
    rows = calls()
    rows.extend(dict(dimension="review", kind="card", stage="review", delay_seconds=seconds)
                for seconds in (2, 5))
    assert structural_floors(rows) == {"barrier_ms": 25000, "per_dimension_ms": 17000}


def test_report_aggregates_phases_and_keeps_draws_and_overheads():
    data = report()
    assert data["job_count"] == data["attempt_count"] == 1
    assert data["complete"]
    expected = {"queue_wait": 500, "judge_wave": 9000, "card_wave": 9000,
                "model_phase": 18100, "last_model_to_score_stored": 200,
                "time_to_feedback_served": 19000, "total": 19100}
    assert {key: value["p50_ms"] for key, value in data["phases_ms"].items()} == expected
    assert all(data["phases_ms"][key]["p95_ms"] == value for key, value in expected.items())
    row = data["jobs"][0]
    assert row["floors_ms"] == {"barrier_ms": 18000, "per_dimension_ms": 10000}
    assert row["overhead_ms"] == {"above_barrier": 100, "above_per_dimension": 8100}
    assert row["calls"] == calls()
    # Nearest-rank percentiles follow the existing workspace-load report convention.
    many = report([job_event(job_id=str(i), replay_target=str(i), queue_wait_ms=i) for i in range(1, 21)])
    assert many["phases_ms"]["queue_wait"]["p50_ms"] == 10
    assert many["phases_ms"]["queue_wait"]["p95_ms"] == 19


@pytest.mark.parametrize("changes", [{"score_stored_ms": None},
                                    {"feedback_served_ms": None}, {"queue_wait_ms": None}, {"succeeded": False}])
def test_report_does_not_count_incomplete_worker_evidence(changes):
    data = report([job_event(**changes)])
    assert not data["complete"]
    assert data["incomplete_attempts"] == ["job:1"]
    assert data["incomplete_codes"] == ["missing_worker_measurements"]


@pytest.mark.parametrize("dirty", [False, True])
def test_load_report_aggregates_worker_evidence_across_replicas(tmp_path, dirty):
    from scripts.scale_gate import add_worker_report
    path, log = tmp_path / "load.json", tmp_path / "containers.log"
    path.write_text('{"passed": true, "failures": []}')
    path.with_suffix(".md").write_text("| Outcome | Count |\n")
    events = [
        {"event": "scale_worker_slots", "worker": "a", "timestamp": 1, "slots_in_use": 1},
        {"event": "scale_worker_slots", "worker": "b", "timestamp": 2, "slots_in_use": 2},
        {"event": "scale_queue_wait", "job_type": "score", "queue_wait_ms": 1500},
        job_event(),
        {"event": "scale_worker_slots", "worker": "a", "timestamp": 3, "slots_in_use": 0},
    ]
    log.write_text("\n".join("worker | INFO:aiw.scale:" + json.dumps(row) for row in reversed(events)))
    assumptions = dict(seed=406, revision="a" * 40, dirty=dirty, workload={"participants": 1},
                       distributions=DISTRIBUTIONS, replay_targets=[TARGET])
    add_worker_report(path, log, assumptions, total_slots=16)
    body = json.loads(path.read_text())
    assert body["passed"]
    assert body["score_job_queue_wait_ms"]["p95_ms"] == 1500
    assert body["worker_slots"]["peak_in_use"] == 3
    assert body["worker_slots"]["configured"] == 16
    assert body["worker_model_assumptions"] == assumptions
    assert body["worker_model_assumptions"]["revision"] == "a" * 40
    assert body["worker_model_assumptions"]["dirty"] is dirty
    assert body["score_replay"]["jobs"][0]["floors_ms"]["barrier_ms"] == 18000
    markdown = path.with_suffix(".md").read_text()
    assert markdown.startswith("| Outcome | Count |")
    assert "| judge_wave | 1 | 9000.000 | 9000.000 |" in markdown
    assert "| description | judge | initial | 9 |" in markdown


@pytest.mark.parametrize("missing", ["all", "job", "target", "milestone"])
def test_load_report_fails_without_worker_measurements(tmp_path, missing):
    from scripts.scale_gate import add_worker_report
    path, log = tmp_path / "load.json", tmp_path / "containers.log"
    path.write_text('{"passed": true, "failures": []}')
    events = [dict(event="scale_worker_slots", worker="a", timestamp=1, slots_in_use=1),
              dict(event="scale_queue_wait", job_type="score", queue_wait_ms=500)]
    if missing not in {"all", "job"}:
        events.append(job_event(feedback_served_ms=None) if missing == "milestone" else job_event())
    log.write_text("\n".join(json.dumps(row) for row in ([] if missing == "all" else events)))
    add_worker_report(path, log, dict(seed=406, workload={}, distributions=DISTRIBUTIONS,
                                     replay_targets=["other" if missing == "target" else TARGET]), total_slots=16)
    body = json.loads(path.read_text())
    assert not body["passed"]
    expected = ["missing_worker_measurements"]
    if missing == "target":
        expected.append("unexpected_score_jobs")
    assert sorted(body["failures"]) == expected


@pytest.mark.parametrize("extra_target", [TARGET, "scale-0:history:task-2"])
def test_load_rejects_extra_score_jobs_even_with_all_expected_measurements(tmp_path, extra_target):
    from scripts.scale_gate import add_worker_report

    path, log = tmp_path / "load.json", tmp_path / "containers.log"
    path.write_text('{"passed": true, "failures": []}')
    events = [dict(event="scale_worker_slots", worker="a", timestamp=1, slots_in_use=1),
              dict(event="scale_queue_wait", job_type="score", queue_wait_ms=500), job_event(),
              job_event(job_id="extra", replay_target=extra_target),
              job_event(job_id="extra", replay_target=extra_target, attempt=2)]
    log.write_text("\n".join(json.dumps(row) for row in events))
    add_worker_report(path, log, dict(seed=406, replay_targets=[TARGET]), total_slots=16)
    body = json.loads(path.read_text())
    assert not body["passed"] and not body["score_replay"]["complete"]
    assert body["failures"] == ["unexpected_score_jobs"]
    assert body["score_replay"]["unexpected_score_jobs"] == 1
    assert body["score_replay"]["job_count"] == 2


def test_load_counts_failed_and_unfinished_extra_jobs_separately(tmp_path):
    from scripts.scale_gate import add_worker_report

    path, log = tmp_path / "load.json", tmp_path / "containers.log"
    path.write_text('{"passed": true, "failures": []}')
    events = [dict(event="scale_worker_slots", worker="a", timestamp=1, slots_in_use=1),
              dict(event="scale_queue_wait", job_type="score", queue_wait_ms=500), job_event(),
              job_event(job_id="clone", replay_target="scale-0:clone:task-2", calls=[], succeeded=False),
              dict(event="job_submitted", job_type="score", job_id="clone"),
              dict(event="job_submitted", job_type="score", job_id="template"),
              dict(event="job_submitted", job_type="annotate_segments", job_id="annotation")]
    log.write_text("\n".join("worker | INFO:aiw.jobs:" + json.dumps(row) for row in events))
    add_worker_report(path, log, dict(seed=406, replay_targets=[TARGET]), total_slots=16)
    body = json.loads(path.read_text())
    assert not body["passed"] and not body["score_replay"]["complete"]
    assert sorted(body["failures"]) == ["missing_worker_measurements", "unexpected_score_jobs"]
    assert body["score_replay"]["unexpected_score_jobs"] == 1
    assert body["score_replay"]["submissions_without_replay"] == 1


@pytest.mark.parametrize("succeeded,code", [(True, "score_job_no_model_calls"), (False, "missing_worker_measurements")])
def test_final_attempt_without_model_calls_uses_success_specific_code(tmp_path, succeeded, code):
    from scripts.scale_gate import add_worker_report
    path, log = tmp_path / "load.json", tmp_path / "containers.log"
    path.write_text('{"passed": true, "failures": []}')
    events = [dict(event="scale_worker_slots", worker="a", timestamp=1, slots_in_use=1),
              dict(event="scale_queue_wait", job_type="score", queue_wait_ms=500), job_event(calls=[], succeeded=succeeded)]
    log.write_text("\n".join(json.dumps(row) for row in events))
    add_worker_report(path, log, dict(seed=406, workload={}, distributions=DISTRIBUTIONS,
                                     replay_targets=[TARGET]), total_slots=16)
    body = json.loads(path.read_text())
    assert not body["passed"] and not body["score_replay"]["complete"]
    assert body["failures"] == [code]
    assert body["score_replay"]["incomplete_codes"] == [code]
    assert body["score_replay"]["jobs"][0]["incomplete_code"] == code
    assert f"| {TARGET} | {code} |" in path.with_suffix(".md").read_text()


def test_claimed_score_without_submission_or_replay_fails_once_per_job(tmp_path):
    from scripts.scale_gate import add_worker_report

    path, log = tmp_path / "load.json", tmp_path / "containers.log"
    path.write_text('{"passed": true, "failures": []}')
    events = [dict(event="scale_worker_slots", worker="a", timestamp=1, slots_in_use=1),
              dict(event="scale_queue_wait", job_type="score", queue_wait_ms=500), job_event(),
              dict(event="job_claimed", job_type="score", job_id="job"),
              dict(event="job_claimed", job_type="score", job_id="unfinished"),
              dict(event="job_claimed", job_type="score", job_id="failed", attempt_count=1),
              dict(event="job_claimed", job_type="score", job_id="failed", attempt_count=2),
              dict(event="job_failed_permanent", job_type="score", job_id="failed"),
              dict(event="job_claimed", job_type="session_timebox_sweep", job_id="sweep")]
    log.write_text("\n".join(json.dumps(row) for row in events))
    add_worker_report(path, log, dict(seed=406, replay_targets=[TARGET]), total_slots=16)
    body = json.loads(path.read_text())
    assert not body["passed"] and not body["score_replay"]["complete"]
    assert body["failures"] == ["missing_worker_measurements"]
    assert body["score_replay"]["submissions_without_replay"] == 2
