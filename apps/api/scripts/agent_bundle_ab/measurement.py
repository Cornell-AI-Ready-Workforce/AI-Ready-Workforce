from __future__ import annotations

from collections import defaultdict
from math import erfc, sqrt
from statistics import mean, median
from typing import Any


def _ranks(values: list[float]) -> list[float]:
    ranks = [0.0] * len(values)
    ordered = sorted(enumerate(values), key=lambda item: item[1])
    index = 0
    while index < len(ordered):
        end = index + 1
        while end < len(ordered) and ordered[end][1] == ordered[index][1]:
            end += 1
        rank = (index + 1 + end) / 2
        for original_index, _value in ordered[index:end]:
            ranks[original_index] = rank
        index = end
    return ranks


def _wilcoxon_signed_rank(deltas: list[float]) -> dict[str, float | int]:
    nonzero = [float(delta) for delta in deltas if delta != 0]
    n = len(nonzero)
    if not n:
        return {"W": 0.0, "n": 0, "z": 0.0, "p_two_sided": 1.0}
    absolute = [abs(delta) for delta in nonzero]
    ranks = _ranks(absolute)
    positive = sum(rank for rank, delta in zip(ranks, nonzero, strict=True) if delta > 0)
    negative = sum(rank for rank, delta in zip(ranks, nonzero, strict=True) if delta < 0)
    tie_counts: dict[float, int] = defaultdict(int)
    for value in absolute:
        tie_counts[value] += 1
    variance = n * (n + 1) * (2 * n + 1) / 24
    variance -= sum(count**3 - count for count in tie_counts.values()) / 48
    expected = n * (n + 1) / 4
    difference = positive - expected
    continuity = 0.5 if difference > 0 else -0.5 if difference < 0 else 0.0
    z = (difference - continuity) / sqrt(variance) if variance else 0.0
    return {
        "W": round(min(positive, negative), 6),
        "n": n,
        "z": round(z, 6),
        "p_two_sided": round(erfc(abs(z) / sqrt(2)), 6),
    }


def _measurement_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    arm_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for result in results:
        if result.get("status") == "completed" and result.get("case_kind") == "assistant":
            arm_groups[f"{result['case_kind']}:{result['arm_id']}"].append(result)
    arm_aggregates: dict[str, dict[str, Any]] = {}
    for key, rows in sorted(arm_groups.items()):
        word_counts = [float(row["response_word_count"]) for row in rows if "response_word_count" in row]
        grades = [float(row["flesch_kincaid_grade"]) for row in rows if "flesch_kincaid_grade" in row]
        compliant = [bool(row["budget_compliant"]) for row in rows if "budget_compliant" in row]
        arm_aggregates[key] = {
            "mean_word_count": round(mean(word_counts), 6) if word_counts else None,
            "median_word_count": round(median(word_counts), 6) if word_counts else None,
            "mean_flesch_kincaid_grade": round(mean(grades), 6) if grades else None,
            "budget_compliance_rate": round(sum(compliant) / len(compliant), 6) if compliant else None,
        }

    paired: dict[str, Any] = {}
    rows = [row for row in results if row.get("status") == "completed" and row.get("case_kind") == "assistant"]
    case_groups: dict[tuple[str, str], dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for row in rows:
        experiment = str(row.get("assistant_experiment_id") or "")
        case_groups[(experiment, str(row.get("case_id") or ""))][str(row.get("arm_id"))].append(row)
    paired["assistant"] = {}
    for metric in ("response_word_count", "flesch_kincaid_grade", "budget_compliant"):
        case_ids: list[str] = []
        deltas: list[float] = []
        for (experiment, case_id), arms in sorted(case_groups.items()):
            if not arms.get("arm_a") or not arms.get("arm_b"):
                continue
            arm_a = [float(row[metric]) for row in arms["arm_a"] if metric in row]
            arm_b = [float(row[metric]) for row in arms["arm_b"] if metric in row]
            if not arm_a or not arm_b:
                continue
            case_ids.append(f"{experiment}--{case_id}" if experiment else case_id)
            deltas.append(round(mean(arm_b) - mean(arm_a), 6))
        paired["assistant"][metric] = {
            "case_ids": case_ids,
            "deltas": deltas,
            "wilcoxon": _wilcoxon_signed_rank(deltas),
        }
    return {
        "arm_aggregates": arm_aggregates,
        "paired_case_deltas": paired,
    }
