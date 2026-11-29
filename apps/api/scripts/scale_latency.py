"""Summarize scale-gate timings and match requests to server telemetry."""

from collections import Counter, defaultdict
import json
import math


def latency_summary(samples: list[float]) -> dict:
    ordered = sorted(samples)
    return {
        "count": len(ordered),
        "p50_ms": ordered[math.ceil(len(ordered) * .5) - 1],
        "p95_ms": ordered[math.ceil(len(ordered) * .95) - 1],
        "p99_ms": ordered[math.ceil(len(ordered) * .99) - 1],
        "max_ms": ordered[-1],
    }


def apply_server_latencies(report, lines):
    samples, seen = defaultdict(list), set()
    requests = report["request_routes"]
    for line in lines:
        start = line.find("{")
        if start < 0:
            continue
        try:
            event = json.loads(line[start:])
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("event") != "request_completed":
            continue
        request_id = event.get("request_id")
        if request_id not in requests or request_id in seen:
            continue
        latency = event.get("latency_ms")
        if not isinstance(latency, (int, float)) or not math.isfinite(latency) or latency < 0:
            continue
        seen.add(request_id)
        samples[requests[request_id]].append(latency)
    report["server_routes"] = {route: latency_summary(values) for route, values in samples.items()}
    counts = Counter(requests.values())
    for route, budget in report["p95_budgets_ms"].items():
        if route == "assistant_turn":
            continue
        if not counts[route] or len(samples[route]) != counts[route]:
            report["failures"].append(f"{route}: missing server latency measurements")
        elif report["server_routes"][route]["p95_ms"] > budget:
            report["failures"].append(f"{route}: p95 exceeds {budget} ms")
    report["server_latency_checked"] = True
    report["passed"] = not report["failures"]
