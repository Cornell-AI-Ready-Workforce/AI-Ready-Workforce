"""Read CloudWatch raw-sample durations and compare matched release windows.

Capture requires an operator-verified, single-release window: release SHA is
provenance, not a CloudWatch dimension. No AWS resources are changed.
https://docs.aws.amazon.com/AmazonCloudWatch/latest/APIReference/API_GetMetricData.html
"""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

OPERATIONS = {
    **dict.fromkeys(("workspace.ready", "workspace.tab", "workspace.file", "workspace.save",
                    "assistant.first_response", "assistant.complete", "assessment.results",
                    "feedback.ready", "workspace.sheet", "organization.ready"), "aiw-browser"),
    **dict.fromkeys(("next.proxy", "next.upstream"), "aiw-app"),
}
MIN_BASELINE = 100
MIN_PERIOD = 20
LATENCY_RATIO = 1.5
ERROR_PERCENT = 2


class BaselineError(ValueError):
    pass


def timestamp(value):
    try:
        result = datetime.fromisoformat(value) if isinstance(value, str) else value
    except ValueError:
        raise BaselineError("Use timezone-aware UTC timestamps.") from None
    if not isinstance(result, datetime) or result.utcoffset() is None:
        raise BaselineError("Use timezone-aware UTC timestamps.")
    return result.astimezone(UTC)


def iso(value):
    return value.isoformat().replace("+00:00", "Z")


def window(start, end):
    start, end = timestamp(start), timestamp(end)
    seconds = int((end - start).total_seconds())
    if start.second or start.microsecond or end.second or end.microsecond or not 180 <= seconds <= 86400:
        raise BaselineError("Use whole-minute windows of 3 minutes through 24 hours.")
    return start, end, seconds


def number(value, *, count=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise BaselineError("Invalid CloudWatch number or report value.")
    if count and value != int(value):
        raise BaselineError("Invalid CloudWatch sample count.")
    return int(value) if count else value


def provenance_valid(provenance):
    patterns = {"account": r"\d{12}", "region": r"[a-z]{2}(?:-[a-z]+)+-\d+",
                "workload": r"[a-z][a-z0-9_-]{0,63}", "release_sha": r"[0-9a-f]{40}"}
    if set(provenance) != patterns.keys() | {"source", "environment", "release_provenance"}:
        raise BaselineError("Unexpected performance provenance fields; recapture the report.")
    if any(not isinstance(provenance.get(key), str) or not re.fullmatch(pattern, provenance[key]) for key, pattern in patterns.items()):
        raise BaselineError("Specify account, region, workload slug, and full release SHA.")
    if provenance.get("source") not in {"live", "synthetic"} or provenance.get("environment") not in {"production", "staging", "development", "test"}:
        raise BaselineError("Specify the measurement source and environment.")
    if provenance.get("release_provenance") != "operator_asserted":
        raise BaselineError("The report must identify operator-asserted release provenance.")


def capture(*, context, region, account, environment, workload, source, release_sha, start, end, operations, now=None):
    start, end, seconds = window(start, end)
    now = now or datetime.now(UTC)
    # Intake accepts samples up to 15 minutes late; allow five more for ingestion.
    if start < now - timedelta(days=14) or end > now - timedelta(minutes=20):
        raise BaselineError("Capture within the last 14 days, ending at least 20 minutes ago.")
    provenance = dict(account=account, region=region, environment=environment, workload=workload,
                      source=source, release_sha=release_sha, release_provenance="operator_asserted")
    provenance_valid(provenance)
    if not operations or len(set(operations)) != len(operations) or set(operations) - OPERATIONS.keys():
        raise BaselineError("Select distinct supported browser or app operations.")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", context):
        raise BaselineError("Specify a valid authmux context.")
    queries, specs = [], {}
    for index, operation in enumerate(operations):
        for field, stat, period, outcome in [
            ("p50_seconds", "p50", seconds, "ok"), ("p95_seconds", "p95", seconds, "ok"),
            ("ok_count", "SampleCount", seconds, "ok"), ("error_count", "SampleCount", seconds, "error"),
            ("minute_p95", "p95", 60, "ok"), ("minute_ok", "SampleCount", 60, "ok"),
            ("minute_error", "SampleCount", 60, "error"),
        ]:
            query_id = f"m{index}_{field}"
            specs[query_id] = (operation, field, period, stat == "SampleCount")
            queries.append({"Id": query_id, "AccountId": account, "ReturnData": True, "MetricStat": {
                "Metric": {"Namespace": "AIW/Service", "MetricName": "aiw.operation.duration", "Dimensions": [
                    {"Name": "service.name", "Value": OPERATIONS[operation]},
                    {"Name": "operation", "Value": operation}, {"Name": "outcome", "Value": outcome},
                ]}, "Period": period, "Stat": stat, "Unit": "Seconds",
            }})
    argv = ["authmux", "exec", "--context", context, "--", "aws", "cloudwatch", "get-metric-data",
            "--region", region, "--start-time", iso(start), "--end-time", iso(end),
            "--metric-data-queries", json.dumps(queries), "--scan-by", "TimestampAscending",
            "--max-datapoints", "100800", "--no-paginate", "--output", "json"]
    try:
        result = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise BaselineError("Guarded CloudWatch read did not complete; check authmux and retry capture.") from None
    if result.returncode:
        raise BaselineError(f"Guarded CloudWatch read failed (exit {result.returncode}); check authmux access and retry capture.")
    try:
        payload = json.loads(result.stdout)
        if payload.get("NextToken") or payload.get("Messages"):
            raise ValueError
        rows = payload["MetricDataResults"]
        if len(rows) != len(specs) or {r["Id"] for r in rows} != specs.keys():
            raise ValueError
        values = {}
        for row in rows:
            operation, field, period, is_count = specs[row["Id"]]
            if row["StatusCode"] != "Complete" or row.get("Messages") or len(row["Timestamps"]) != len(row["Values"]):
                raise ValueError
            points = {}
            for time, value in zip(row["Timestamps"], row["Values"], strict=True):
                time = timestamp(time)
                if time in points or not start <= time < end or (time - start).total_seconds() % period:
                    raise ValueError
                points[time] = number(value, count=is_count)
            values[(operation, field)] = points
    except (KeyError, TypeError, ValueError, AttributeError):
        raise BaselineError("CloudWatch data is incomplete or misaligned; recapture a complete, aligned window.") from None
    report = {"schema": 1, "unit": "Seconds", "provenance": provenance,
              "window": {"start": iso(start), "end": iso(end)}, "operations": {}}
    for operation in operations:
        summary = {field: values[(operation, field)].get(start, 0 if field.endswith("count") else None)
                   for field in ("p50_seconds", "p95_seconds", "ok_count", "error_count")}
        summary["service"] = OPERATIONS[operation]
        summary["minutes"] = [{"timestamp": iso(time),
                               "ok_count": values[(operation, "minute_ok")].get(time, 0),
                               "error_count": values[(operation, "minute_error")].get(time, 0),
                               "p95_seconds": values[(operation, "minute_p95")].get(time)}
                              for time in (start + timedelta(seconds=i) for i in range(0, seconds, 60))]
        report["operations"][operation] = summary
    validate_report(report)
    return report


def validate_report(report):
    try:
        return _validate_report(report)
    except (KeyError, TypeError, AttributeError):
        raise BaselineError("Malformed performance report; recapture it.") from None


def _validate_report(report):
    if report.get("schema") != 1 or report.get("unit") != "Seconds":
        raise BaselineError("Unsupported performance report schema or unit.")
    provenance_valid(report["provenance"])
    start, end, seconds = window(**report["window"])
    if not report["operations"] or set(report["operations"]) - OPERATIONS.keys():
        raise BaselineError("Unsupported operation in performance report.")
    for operation, row in report["operations"].items():
        if row["service"] != OPERATIONS[operation] or len(row["minutes"]) != seconds // 60:
            raise BaselineError("Invalid service or minute coverage in performance report.")
        for point in [row, *row["minutes"]]:
            for key in ("ok_count", "error_count"):
                number(point[key], count=True)
            if point["p95_seconds"] is not None:
                number(point["p95_seconds"])
            if not point["ok_count"] and point["p95_seconds"] is not None:
                raise BaselineError("Percentiles require successful samples.")
        if row["p50_seconds"] is not None:
            number(row["p50_seconds"])
            if row["p95_seconds"] is not None and row["p50_seconds"] > row["p95_seconds"]:
                raise BaselineError("Invalid percentile order in performance report.")
        if any(timestamp(m["timestamp"]) != start + timedelta(minutes=i) for i, m in enumerate(row["minutes"])):
            raise BaselineError("Invalid minute alignment in performance report.")
        if any(sum(m[key] for m in row["minutes"]) != row[key] for key in ("ok_count", "error_count")):
            raise BaselineError("CloudWatch window and minute counts differ; recapture after ingestion settles.")
    return start, end, seconds


def baseline_ready(row):
    return row["ok_count"] >= MIN_BASELINE and row["p50_seconds"] is not None and row["p95_seconds"] is not None and row["p95_seconds"] > 0


def terraform_values(report):
    validate_report(report)
    if not all(baseline_ready(row) for row in report["operations"].values()):
        raise BaselineError(f"Baseline needs {MIN_BASELINE} successes and a positive p95 for every selected operation.")
    return {"performance_baseline_seconds": {operation: row["p95_seconds"] for operation, row in report["operations"].items()}}


def compare(prior, current):
    _, before_end, before_seconds = validate_report(prior)
    after_start, _, after_seconds = validate_report(current)
    compared_fields = ("account", "region", "environment", "workload", "source")
    if (before_seconds != after_seconds or prior["operations"].keys() != current["operations"].keys()
            or any(prior["provenance"][field] != current["provenance"][field] for field in compared_fields)):
        raise BaselineError("Reports are not comparable; match source, environment, workload, operations and window length.")
    if before_end > after_start:
        raise BaselineError("Baseline and candidate windows must not overlap.")
    results = {}
    for operation, row in current["operations"].items():
        prior_row = prior["operations"][operation]
        limit = prior_row["p95_seconds"] * LATENCY_RATIO if baseline_ready(prior_row) else None
        latency, errors, eligible = [], [], []
        for point in row["minutes"]:
            total = point["ok_count"] + point["error_count"]
            latency_ready = point["ok_count"] >= MIN_PERIOD and point["p95_seconds"] is not None
            latency.append(limit is not None and latency_ready and point["p95_seconds"] > limit)
            errors.append(total >= MIN_PERIOD and point["error_count"] * 100 > ERROR_PERCENT * total)
            eligible.append(latency_ready and total >= MIN_PERIOD)
        latency_breaches = max(sum(latency[i:i + 3]) for i in range(len(latency) - 2))
        error_breaches = max(sum(errors[i:i + 3]) for i in range(len(errors) - 2))
        status = "regression" if max(latency_breaches, error_breaches) >= 2 else "pass"
        if status == "pass" and (limit is None or row["p50_seconds"] is None or row["p95_seconds"] is None or not all(eligible)):
            status = "insufficient_data"
        total = row["ok_count"] + row["error_count"]
        results[operation] = {"status": status, "baseline_p95_seconds": prior_row["p95_seconds"],
                              "latency_limit_seconds": limit, "latency_breaches": latency_breaches,
                              "error_breaches": error_breaches, "ok_count": row["ok_count"],
                              "error_count": row["error_count"], "p50_seconds": row["p50_seconds"],
                              "p95_seconds": row["p95_seconds"],
                              "error_percent": row["error_count"] * 100 / total if total else None}
    statuses = {row["status"] for row in results.values()}
    status = "regression" if "regression" in statuses else "insufficient_data" if "insufficient_data" in statuses else "pass"
    return {"status": status, "baseline": {"provenance": prior["provenance"], "window": prior["window"]},
            "candidate": {"provenance": current["provenance"], "window": current["window"]}, "operations": results}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    capture_parser = commands.add_parser("capture")
    for field in ("context", "region", "account", "environment", "workload", "source", "release-sha", "start", "end"):
        capture_parser.add_argument(f"--{field}", required=True)
    capture_parser.add_argument("--operation", action="append", choices=OPERATIONS, dest="operations")
    compare_parser = commands.add_parser("compare")
    compare_parser.add_argument("baseline", type=Path)
    compare_parser.add_argument("candidate", type=Path)
    thresholds_parser = commands.add_parser("tfvars")
    thresholds_parser.add_argument("baseline", type=Path)
    for command in (capture_parser, compare_parser, thresholds_parser):
        command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "capture":
            values = vars(args).copy()
            del values["command"], values["output"]
            values["operations"] = args.operations or list(OPERATIONS)
            result = capture(**values)
            status = "ready" if all(baseline_ready(row) for row in result["operations"].values()) else "insufficient_data"
        else:
            prior = json.loads(args.baseline.read_text())
            if args.command == "compare":
                result = compare(prior, json.loads(args.candidate.read_text()))
                status = result["status"]
            else:
                result, status = terraform_values(prior), "ready"
        args.output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
        print(json.dumps({"status": status}))
        return 0 if status in {"pass", "ready"} else 2
    except BaselineError as error:
        print(json.dumps({"status": "error", "detail": str(error)}))
    except (OSError, ValueError, TypeError, KeyError):
        print(json.dumps({"status": "error", "detail": "Invalid performance report or output path; recapture and check the path."}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
