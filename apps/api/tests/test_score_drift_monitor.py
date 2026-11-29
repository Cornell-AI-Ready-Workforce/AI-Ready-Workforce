import json
from pathlib import Path

from app.services.score_drift import evaluate_drift, run_benchmark_fixture


def test_drift_monitor_compares_objective_metrics() -> None:
    baseline = {
        "case_a": {
            "query_attempt_count": 2,
            "query_error_rate": 0.5,
            "verification_steps": 2,
        }
    }
    current = {
        "case_a": {
            "query_attempt_count": 2,
            "query_error_rate": 0.5,
            "verification_steps": 2,
        }
    }

    result = evaluate_drift(baseline, current)

    assert result == {
        "pass": True,
        "checked_cases": 1,
        "checked_metrics": 3,
        "drift_count": 0,
        "metric_mismatch_count": 0,
        "drifts": [],
    }


def test_benchmark_fixture_extracts_objective_metrics_without_scoring(tmp_path) -> None:
    fixture = tmp_path / "objective_drift.json"
    fixture.write_text(
        json.dumps(
            {
                "baseline": {"case_a": {"query_attempt_count": 1}},
                "cases": {
                    "case_a": {
                        "events": [
                            {"event_type": "sql_query_run", "payload": {}}
                        ]
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    result = run_benchmark_fixture(fixture)

    assert result["pass"] is True
    assert result["checked_metrics"] == 1


def test_drift_monitor_passes_for_default_fixture():
    fixture_path = Path(__file__).resolve().parents[1] / "fixtures" / "scoring_benchmark.json"
    benchmark = run_benchmark_fixture(fixture_path)
    assert benchmark["pass"] is True
    assert benchmark["checked_cases"] >= 3
    assert benchmark["checked_metrics"] == 18
    assert benchmark["drift_count"] == 0
    assert benchmark["metric_mismatch_count"] == 0


def test_drift_monitor_detects_metric_drift():
    baseline = {
        "case_a": {"query_error_rate": 0.5, "verification_steps": 2},
    }
    current = {
        "case_a": {"query_error_rate": 0.25, "verification_steps": 2},
    }
    result = evaluate_drift(baseline, current)
    assert result["pass"] is False
    assert result["metric_mismatch_count"] == 1
    assert result["drifts"] == [
        {
            "case_id": "case_a",
            "reason": "metric_mismatch",
            "metric": "query_error_rate",
            "expected": 0.5,
            "actual": 0.25,
        }
    ]


def test_drift_monitor_detects_fixture_metric_mismatch(tmp_path):
    fixture_path = Path(__file__).resolve().parents[1] / "fixtures" / "scoring_benchmark.json"
    payload = fixture_path.read_text(encoding="utf-8")
    mutated = payload.replace('"query_error_rate": 0.5', '"query_error_rate": 0.25')
    temp_fixture = tmp_path / "scoring_benchmark_temp_metric_mismatch.json"
    temp_fixture.write_text(mutated, encoding="utf-8")
    result = run_benchmark_fixture(temp_fixture)
    assert result["pass"] is False
    assert result["metric_mismatch_count"] == 1
