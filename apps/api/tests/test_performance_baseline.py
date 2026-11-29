import copy
import json
import subprocess
from datetime import UTC, datetime, timedelta

import pytest

from scripts import performance_baseline as baseline


START = datetime(2026, 10, 29, 0, 0, tzinfo=UTC)
OPERATION = "workspace.save"


def capture(monkeypatch, *, start=START, minutes=None, summary_p95=2.0, source="live", mutate=None, settling_minutes=20):
    minutes = minutes or [(40, 0, 2.0)] * 3
    end = start + timedelta(minutes=3)
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        queries = json.loads(argv[argv.index("--metric-data-queries") + 1])
        rows = []
        for query in queries:
            metric = query["MetricStat"]
            outcome = next(d["Value"] for d in metric["Metric"]["Dimensions"] if d["Name"] == "outcome")
            if metric["Period"] == 180:
                value = {"p50": 1.0, "p95": summary_p95, "SampleCount": sum(m[0 if outcome == "ok" else 1] for m in minutes)}[metric["Stat"]]
                values = [value] if value else []
                timestamps = [start.isoformat()] if values else []
            else:
                pairs = [(start + timedelta(minutes=i), m[2] if metric["Stat"] == "p95" else m[0 if outcome == "ok" else 1]) for i, m in enumerate(minutes)]
                pairs = [(timestamp.isoformat(), value) for timestamp, value in pairs if value is not None and (value or metric["Stat"] == "p95")]
                timestamps, values = map(list, zip(*pairs)) if pairs else ([], [])
            rows.append({"Id": query["Id"], "StatusCode": "Complete", "Timestamps": timestamps, "Values": values, "Label": "private-label"})
        payload = {"MetricDataResults": rows}
        if mutate:
            mutate(payload)
        return subprocess.CompletedProcess(argv, 0, json.dumps(payload), "private-stderr")

    monkeypatch.setattr(baseline.subprocess, "run", run)
    report = baseline.capture(
        context="aiw-prod", region="us-east-1", account="123456789012",
        environment="production", workload="workspace-smoke-v1", source=source,
        release_sha=("a" if start == START else "b") * 40,
        start=start, end=end, operations=[OPERATION], now=end + timedelta(minutes=settling_minutes),
    )
    return report, calls


def test_capture_keeps_cloudwatch_window_percentiles_and_safe_provenance(monkeypatch):
    report, calls = capture(monkeypatch, minutes=[(40, 0, 1), (40, 0, 2), (40, 0, 40)], summary_p95=7)
    row = report["operations"][OPERATION]
    assert row["p95_seconds"] == 7  # Never average the three minute percentiles.
    assert row["ok_count"] == 120
    assert row["error_count"] == 0
    assert [m["p95_seconds"] for m in row["minutes"]] == [1, 2, 40]
    assert report["provenance"]["release_provenance"] == "operator_asserted"
    assert report["provenance"]["release_sha"] == "a" * 40
    assert "private" not in json.dumps(report)
    argv, _ = calls[0]
    assert argv[:8] == ["authmux", "exec", "--context", "aiw-prod", "--", "aws", "cloudwatch", "get-metric-data"]
    assert "--no-paginate" in argv
    queries = json.loads(argv[argv.index("--metric-data-queries") + 1])
    assert all(q["AccountId"] == "123456789012" and q["MetricStat"]["Unit"] == "Seconds" for q in queries)
    assert {q["MetricStat"]["Period"] for q in queries} == {60, 180}
    assert baseline.terraform_values(report) == {"performance_baseline_seconds": {OPERATION: 7}}


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(NextToken="private-token"),
    lambda p: p["MetricDataResults"][0].update(StatusCode="PartialData"),
    lambda p: p["MetricDataResults"].pop(),
    lambda p: p["MetricDataResults"][0].update(Values=[float("nan")]),
    lambda p: p["MetricDataResults"][0].update(Timestamps=[(START - timedelta(minutes=1)).isoformat()]),
    lambda p: p["MetricDataResults"][0].update(Values=[1, 2]),
])
def test_capture_rejects_incomplete_or_invalid_cloudwatch_data(monkeypatch, mutate):
    with pytest.raises(baseline.BaselineError, match="CloudWatch"):
        capture(monkeypatch, mutate=mutate)


def test_guarded_read_failure_is_sanitized(monkeypatch):
    def fail(*args, **kwargs):
        return subprocess.CompletedProcess(args[0], 10, "private-token", "private-url")
    monkeypatch.setattr(baseline.subprocess, "run", fail)
    with pytest.raises(baseline.BaselineError, match="exit 10") as error:
        baseline.capture(context="aiw-prod", region="us-east-1", account="123456789012", environment="production", workload="smoke", source="live", release_sha="a" * 40, start=START, end=START + timedelta(minutes=3), operations=[OPERATION], now=START + timedelta(minutes=23))
    assert "private" not in str(error.value)


def test_capture_rejects_a_window_still_accepting_late_browser_samples(monkeypatch):
    with pytest.raises(baseline.BaselineError, match="20 minutes"):
        capture(monkeypatch, settling_minutes=19)


def test_compare_requires_two_breaches_and_keeps_boundaries_inclusive(monkeypatch):
    prior, _ = capture(monkeypatch)
    current, _ = capture(monkeypatch, start=START + timedelta(minutes=3), minutes=[(49, 1, 3.0)] * 3)
    assert baseline.compare(prior, current)["status"] == "pass"
    current["operations"][OPERATION]["minutes"][0]["p95_seconds"] = 3.1
    assert baseline.compare(prior, current)["status"] == "pass"
    current["operations"][OPERATION]["minutes"][1]["p95_seconds"] = 3.1
    result = baseline.compare(prior, current)
    assert result["status"] == "regression"
    assert result["operations"][OPERATION]["latency_breaches"] == 2


def test_error_alarm_needs_completed_samples_not_successful_samples(monkeypatch):
    prior, _ = capture(monkeypatch)
    current, _ = capture(monkeypatch, start=START + timedelta(minutes=3), minutes=[(0, 20, None), (0, 20, None), (40, 0, 2)])
    result = baseline.compare(prior, current)
    assert result["status"] == "regression"
    assert result["operations"][OPERATION]["error_breaches"] == 2


def test_sparse_baseline_cannot_produce_thresholds_or_pass_comparison(monkeypatch):
    prior, _ = capture(monkeypatch, minutes=[(20, 0, 2)] * 3)
    current, _ = capture(monkeypatch, start=START + timedelta(minutes=3))
    assert baseline.compare(prior, current)["status"] == "insufficient_data"
    with pytest.raises(baseline.BaselineError, match="100"):
        baseline.terraform_values(prior)


@pytest.mark.parametrize(("field", "value"), [
    ("account", "210987654321"),
    ("region", "us-west-2"),
    ("environment", "staging"),
    ("source", "synthetic"),
    ("workload", "different"),
])
def test_compare_rejects_unlike_workloads_or_sources(monkeypatch, field, value):
    prior, _ = capture(monkeypatch)
    current, _ = capture(monkeypatch, start=START + timedelta(minutes=3))
    current["provenance"][field] = value
    with pytest.raises(baseline.BaselineError, match="comparable"):
        baseline.compare(prior, current)


def test_compare_rejects_overlapping_release_windows_and_unknown_operations(monkeypatch):
    prior, _ = capture(monkeypatch)
    with pytest.raises(baseline.BaselineError, match="overlap"):
        baseline.compare(prior, copy.deepcopy(prior))
    other = copy.deepcopy(prior)
    other["operations"]["candidate.private"] = other["operations"].pop(OPERATION)
    with pytest.raises(baseline.BaselineError, match="operation"):
        baseline.terraform_values(other)


@pytest.mark.parametrize("minutes", [[(19, 0, 2)] * 3, [(40, 0, 2), (0, 0, None), (40, 0, 2)]])
def test_cli_writes_comparison_evidence_and_returns_nonzero_for_insufficient_data(monkeypatch, tmp_path, minutes):
    prior, _ = capture(monkeypatch)
    current, _ = capture(monkeypatch, start=START + timedelta(minutes=3), minutes=minutes)
    files = [tmp_path / name for name in ("baseline.json", "candidate.json", "comparison.json")]
    files[0].write_text(json.dumps(prior))
    files[1].write_text(json.dumps(current))
    assert baseline.main(["compare", str(files[0]), str(files[1]), "--output", str(files[2])]) == 2
    assert json.loads(files[2].read_text())["status"] == "insufficient_data"


@pytest.mark.parametrize("mutate", [
    lambda report: report["provenance"].update(candidate_email="private@example.test"),
    lambda report: report.update(unit="Milliseconds"),
    lambda report: report["operations"][OPERATION].update(ok_count=121),
    lambda report: report["operations"][OPERATION].pop("minutes"),
])
def test_rejects_malformed_report_without_echoing_private_values(monkeypatch, mutate):
    report, _ = capture(monkeypatch)
    mutate(report)
    with pytest.raises(baseline.BaselineError) as error:
        baseline.terraform_values(report)
    assert "private" not in str(error.value)


def test_absent_cloudwatch_data_cannot_establish_baseline(monkeypatch):
    def empty(payload):
        for row in payload["MetricDataResults"]:
            row.update(Values=[], Timestamps=[])
    report, _ = capture(monkeypatch, mutate=empty)
    assert report["operations"][OPERATION]["p95_seconds"] is None
    with pytest.raises(baseline.BaselineError, match="100"):
        baseline.terraform_values(report)


def test_cli_rejects_non_object_report_without_traceback(tmp_path, capsys):
    report = tmp_path / "report.json"
    report.write_text('["private@example.test"]')
    output = tmp_path / "thresholds.json"
    assert baseline.main(["tfvars", str(report), "--output", str(output)]) == 2
    assert not output.exists()
    assert "private" not in capsys.readouterr().out
