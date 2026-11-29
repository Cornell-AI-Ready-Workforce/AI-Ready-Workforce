"""Database-free score-job phase aggregation and matched replay comparisons."""
from __future__ import annotations

import json
from statistics import median

from scripts.scale_latency import latency_summary
from scripts.scale_replay import structural_floors

PHASES = ("queue_wait", "judge_wave", "card_wave", "model_phase", "last_model_to_score_stored",
          "time_to_feedback_served", "total")


def replay_report(events, *, seed, workload, distributions):
    attempts = [dict(row) for row in events if row["event"] == "scale_score_job"]
    latest = {}
    for row in sorted(attempts, key=lambda row: row["attempt"]):
        latest[row["job_id"]] = row
    samples = {phase: [] for phase in PHASES}
    incomplete, jobs = [], []
    for row in sorted(latest.values(), key=lambda row: row["replay_target"]):
        calls = row["calls"]
        waves = {kind: [call for call in calls if call["kind"] == kind] for kind in ("judge", "card")}
        if (not row["succeeded"] or row["seed"] != seed or not all(waves.values())
                or any(row[key] is None for key in ("queue_wait_ms", "score_stored_ms", "feedback_served_ms"))):
            row["incomplete_code"] = (
                "score_job_no_model_calls" if row["succeeded"] and not calls else "missing_worker_measurements"
            )
            incomplete.append(f"{row['job_id']}:{row['attempt']}")
            jobs.append(row)
            continue
        first, last = min(c["start_ms"] for c in calls), max(c["end_ms"] for c in calls)
        phases = {f"{kind}_wave": max(c["end_ms"] for c in wave) - min(c["start_ms"] for c in wave)
                  for kind, wave in waves.items()}
        phases.update(queue_wait=row["queue_wait_ms"], model_phase=last - first,
                      last_model_to_score_stored=row["score_stored_ms"] - last,
                      time_to_feedback_served=row["age_ms"] + row["feedback_served_ms"],
                      total=row["age_ms"] + row["finished_ms"])
        floors = structural_floors(calls)
        row.update(phases_ms=phases, floors_ms=floors,
                   overhead_ms={"above_barrier": phases["model_phase"] - floors["barrier_ms"],
                                "above_per_dimension": phases["model_phase"] - floors["per_dimension_ms"]})
        jobs.append(row)
        for phase, value in phases.items():
            samples[phase].append(value)
    return dict(seed=seed, workload=workload, distributions=distributions,
                distribution_assumption="Capped lognormal; defaults are assumptions: median 26 s, p95 109 s, cap 175 s.",
                job_count=len(jobs), attempt_count=len(attempts), complete=bool(jobs) and not incomplete,
                incomplete_attempts=incomplete,
                incomplete_codes=sorted({row["incomplete_code"] for row in jobs if "incomplete_code" in row}),
                phases_ms={phase: latency_summary(values) if values else None for phase, values in samples.items()},
                jobs=jobs, prior_attempts=[row for row in attempts if row is not latest[row["job_id"]]])


def _draws(report):
    return sorted((job["replay_target"], call["dimension"], call["kind"], call["stage"], call["delay_seconds"])
                  for job in report["jobs"] for call in job["calls"])


def compare_reports(before, after):
    for label, report in (("before", before), ("after", after)):
        attempts, jobs = report["attempt_count"], report["job_count"]
        max_attempt = max((job["attempt"] for job in report["jobs"]), default=0)
        if attempts != jobs or max_attempt > 1:
            raise ValueError(f"{label} report has retries: attempt_count={attempts}, job_count={jobs}, "
                             f"max_job_attempt={max_attempt}")
    for key in ("seed", "workload", "distributions"):
        if before[key] != after[key]:
            raise ValueError(f"Replay {key} differs")
    if not before["complete"] or not after["complete"]:
        raise ValueError("Replay evidence is incomplete")
    if _draws(before) != _draws(after):
        raise ValueError("Replay targets, stages or drawn delays differ")
    return {phase: {percentile: after["phases_ms"][phase][percentile] - before["phases_ms"][phase][percentile]
                    for percentile in ("p50_ms", "p95_ms")} for phase in PHASES}


def paired_model_differences(before, after):
    """Summarize matched-target differences, rather than subtracting two cohort percentiles."""
    baseline = {job["replay_target"]: job for job in before["jobs"]}
    differences = [job["phases_ms"]["model_phase"] - baseline[job["replay_target"]]["phases_ms"]["model_phase"]
                   for job in after["jobs"]]
    return {"model_phase": {"count": len(differences), "median_ms": median(differences),
                            "p95_ms": latency_summary(differences)["p95_ms"]}}


def markdown_report(report):
    lines = ["\n| Score phase | Jobs | p50 ms | p95 ms |", "| --- | ---: | ---: | ---: |"]
    for phase, summary in report["phases_ms"].items():
        if summary is not None:
            lines.append(f"| {phase} | {summary['count']} | {summary['p50_ms']:.3f} | {summary['p95_ms']:.3f} |")
    lines += [f"\nScore jobs: {report['job_count']}. Attempts: {report['attempt_count']}. Seed: {report['seed']}.",
              report["distribution_assumption"], "", "```json", json.dumps(report["distributions"], sort_keys=True), "```", "",
              "| Replay target | Model phase ms | Barrier floor ms | Per-dimension floor ms | Above barrier ms | Above per-dimension ms |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for job in report["jobs"]:
        if "floors_ms" not in job:
            lines.append(f"| {job['replay_target']} | {job['incomplete_code']} | | | | |")
            continue
        lines.append(f"| {job['replay_target']} | {job['phases_ms']['model_phase']:.3f} | "
                     f"{job['floors_ms']['barrier_ms']:.3f} | {job['floors_ms']['per_dimension_ms']:.3f} | "
                     f"{job['overhead_ms']['above_barrier']:.3f} | {job['overhead_ms']['above_per_dimension']:.3f} |")
    lines += ["", "| Replay target | Dimension | Kind | Stage | Drawn seconds |", "| --- | --- | --- | --- | ---: |"]
    for job in report["jobs"]:
        for call in job["calls"]:
            lines.append(f"| {job['replay_target']} | {call['dimension']} | {call['kind']} | {call['stage']} | {call['delay_seconds']!r} |")
    return "\n".join(lines) + "\n"
