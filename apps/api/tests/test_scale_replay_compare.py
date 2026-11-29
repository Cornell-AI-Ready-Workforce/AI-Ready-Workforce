"""Matched replay comparisons and CLI refusals, without PostgreSQL."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys

import pytest

from scripts.scale_replay_report import compare_reports
from test_scale_replay import calls, job_event, report


def command(tmp_path, before, after, before_identity=None, after_identity=None):
    paths = [tmp_path / name for name in ("before.json", "after.json")]
    default = {"revision": "a" * 40, "dirty": False}
    for path, data, identity in zip(paths, (before, after), (before_identity, after_identity)):
        path.write_text(json.dumps({"score_replay": data,
                                    "worker_model_assumptions": default if identity is None else identity}))
    script = Path(__file__).resolve().parents[1] / "scripts/scale_replay_compare.py"
    return subprocess.run([sys.executable, str(script), *map(str, paths)], capture_output=True, text=True)


def test_report_exposes_card_after_own_judge_with_identical_draws(tmp_path):
    pipelined = calls()
    pipelined[2].update(start_ms=9100, end_ms=10100)
    pipelined[3].update(start_ms=1100, end_ms=10100)
    before, after = report(), report([job_event(calls=pipelined, score_stored_ms=10300,
                                               feedback_served_ms=10400, finished_ms=10500)])
    assert before["jobs"][0]["floors_ms"] == after["jobs"][0]["floors_ms"]
    assert after["jobs"][0]["phases_ms"]["model_phase"] == 10000
    assert after["jobs"][0]["overhead_ms"]["above_per_dimension"] == 0
    assert compare_reports(before, after)["model_phase"] == {"p50_ms": -8100, "p95_ms": -8100}
    result = command(tmp_path, before, after)
    assert result.returncode == 0, result.stderr
    assert "| model_phase | 1 | -8100.000 | -8100.000 |" in result.stdout


@pytest.mark.parametrize("after_revision", ["a" * 40, "b" * 40])
def test_compare_reports_prints_revisions_and_phase_differences(tmp_path, after_revision):
    before, after = report(), report([job_event(queue_wait_ms=800, age_ms=800, finished_ms=19000)])
    diff = compare_reports(before, after)
    assert diff["queue_wait"] == {"p50_ms": 300, "p95_ms": 300}
    assert diff["total"] == {"p50_ms": 700, "p95_ms": 700}
    result = command(tmp_path, before, after, after_identity={"revision": after_revision, "dirty": False})
    assert result.returncode == 0, result.stderr
    assert f"Before revision: {'a' * 40}\nAfter revision: {after_revision}\n" in result.stdout
    assert "| queue_wait | 300.000 | 300.000 |" in result.stdout
    assert "Queue-order-dependent phases: queue_wait, time_to_feedback_served, total." in result.stdout
    assert "| Paired target delta (after - before) | Targets | Median ms | p95 ms |" in result.stdout


@pytest.mark.parametrize("side", ["before", "after"])
@pytest.mark.parametrize("identity", [{}, {"worker_model_assumptions": {}},
                                      {"worker_model_assumptions": {"revision": None}},
                                      {"worker_model_assumptions": {"revision": "  "}}])
def test_compare_command_refuses_missing_revision(tmp_path, side, identity):
    paths = [tmp_path / f"{name}.json" for name in ("before", "after")]
    for path in paths:
        metadata = identity if path.stem == side else {"worker_model_assumptions": {"revision": "a" * 40, "dirty": False}}
        path.write_text(json.dumps({"score_replay": report(), **metadata}))
    script = Path(__file__).resolve().parents[1] / "scripts/scale_replay_compare.py"
    result = subprocess.run([sys.executable, str(script), *map(str, paths)], capture_output=True, text=True)
    assert result.returncode == 2
    assert f"{side} report missing revision at worker_model_assumptions.revision" in result.stderr
    assert not result.stdout


@pytest.mark.parametrize("field", ["seed", "workload", "distributions", "draws", "incomplete"])
def test_compare_refuses_incomparable_reports(field):
    before, after = report(), deepcopy(report())
    if field == "seed":
        after[field] += 1
    elif field == "workload":
        after[field]["participants"] += 1
    elif field == "distributions":
        after[field]["card"]["cap"] += 1
    elif field == "draws":
        after["jobs"][0]["calls"][0]["delay_seconds"] += 1
    else:
        after["complete"] = False
    with pytest.raises(ValueError):
        compare_reports(before, after)


@pytest.mark.parametrize("side", ["before", "after"])
def test_compare_refuses_retried_jobs_and_names_the_report_and_count(tmp_path, side):
    failed = job_event(succeeded=False, calls=[], score_stored_ms=None, feedback_served_ms=None)
    retried = report([failed, job_event(attempt=2, age_ms=120500)])
    before, after = (retried, report()) if side == "before" else (report(), retried)
    assert retried["complete"] and retried["attempt_count"] == 2 and retried["job_count"] == 1
    message = f"{side} report has retries: attempt_count=2, job_count=1"
    with pytest.raises(ValueError, match=message):
        compare_reports(before, after)
    result = command(tmp_path, before, after)
    assert result.returncode == 2 and message in result.stderr


def test_compare_refuses_later_attempt_even_if_prior_worker_log_is_absent():
    after = report([job_event(attempt=2)])
    with pytest.raises(ValueError, match="after report has retries.*max_job_attempt=2"):
        compare_reports(report(), after)


def test_paired_target_deltas_are_not_differences_of_percentiles(tmp_path):
    def target_event(target, phase, arm):
        event = job_event(job_id=f"{arm}-{target}", replay_target=target)
        end = event["calls"][0]["start_ms"] + phase
        event["calls"][-1]["end_ms"] = end
        event.update(score_stored_ms=end + 200, feedback_served_ms=end + 300, finished_ms=end + 400)
        return event

    before = report([target_event("a", 20000, "before"), target_event("b", 40000, "before")])
    after = report([target_event("a", 35000, "after"), target_event("b", 41000, "after")])
    after["jobs"].reverse()
    result = command(tmp_path, before, after)
    assert result.returncode == 0, result.stderr
    assert "| model_phase | 15000.000 | 1000.000 |" in result.stdout
    # Paired target deltas are +15000 and +1000: median +8000, nearest-rank p95 +15000.
    paired_table = result.stdout[result.stdout.index("| Paired target delta"):]
    assert paired_table == (
        "| Paired target delta (after - before) | Targets | Median ms | p95 ms |\n"
        "| --- | ---: | ---: | ---: |\n"
        "| model_phase | 2 | 8000.000 | 15000.000 |\n"
    )


@pytest.mark.parametrize("side", ["before", "after"])
def test_compare_refuses_dirty_working_tree(tmp_path, side):
    identity = {"revision": "a" * 40, "dirty": True}
    options = {f"{side}_identity": identity}
    result = command(tmp_path, report(), report(), **options)
    assert result.returncode == 2
    assert f"{side} report is from a dirty working tree" in result.stderr
    assert not result.stdout


@pytest.mark.parametrize("side", ["before", "after"])
def test_compare_refuses_missing_dirty_flag(tmp_path, side):
    options = {f"{side}_identity": {"revision": "a" * 40}}
    result = command(tmp_path, report(), report(), **options)
    assert result.returncode == 2
    assert f"{side} report missing boolean dirty flag at worker_model_assumptions.dirty" in result.stderr
