from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from app.services.scoring import compute_objective_metrics


def evaluate_drift(
    baseline: dict[str, dict[str, Any]],
    current: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    drifts: list[dict[str, Any]] = []
    checked_cases = 0
    checked_metrics = 0
    metric_mismatch_count = 0

    for case_id, baseline_case in baseline.items():
        current_case = current.get(case_id)
        if current_case is None:
            drifts.append({"case_id": case_id, "reason": "missing_current_case"})
            continue
        checked_cases += 1

        for metric_name, expected in baseline_case.items():
            checked_metrics += 1
            if metric_name not in current_case:
                metric_mismatch_count += 1
                drifts.append(
                    {
                        "case_id": case_id,
                        "reason": "missing_metric",
                        "metric": metric_name,
                    }
                )
                continue
            actual = current_case[metric_name]
            if actual != expected:
                metric_mismatch_count += 1
                drifts.append(
                    {
                        "case_id": case_id,
                        "reason": "metric_mismatch",
                        "metric": metric_name,
                        "expected": expected,
                        "actual": actual,
                    }
                )

    return {
        "pass": len(drifts) == 0,
        "checked_cases": checked_cases,
        "checked_metrics": checked_metrics,
        "drift_count": len(drifts),
        "metric_mismatch_count": metric_mismatch_count,
        "drifts": drifts,
    }


def run_benchmark_fixture(path: str | Path) -> dict[str, Any]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    baseline = payload.get("baseline", {})
    cases = payload.get("cases", {})

    current: dict[str, dict[str, Any]] = {}
    for case_id, case_payload in cases.items():
        events = case_payload.get("events", [])
        current[case_id] = compute_objective_metrics(events)

    return evaluate_drift(baseline, current)
