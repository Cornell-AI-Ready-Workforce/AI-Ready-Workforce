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


def log_events(lines):
    for line in lines:
        start = line.find("{")
        if start < 0:
            continue
        try:
            event = json.loads(line[start:])
        except ValueError:
            continue
        if isinstance(event, dict):
            yield line[:start].partition("|")[0].strip(), event


def apply_server_latencies(report, lines):
    samples, seen = defaultdict(list), set()
    requests = report["request_routes"]
    for _, event in log_events(lines):
        if event.get("event") != "request_completed":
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
            report["failures"].append(f"{route}: server p95 exceeds {budget} ms")
    report["server_latency_checked"] = True
    report["passed"] = not report["failures"]


def add_capacity_report(report, stats, services, lines):
    # Docker reports 100% per CPU. Each app replica is limited to half a CPU.
    apps = {name for name, service in services.items() if service == "app"}
    samples = [row for row in stats if row["Name"] in apps]
    cpu = sorted(float(row["CPUPerc"].removesuffix("%")) / 0.5 for row in samples)
    if not apps or apps != {row["Name"] for row in samples}:
        report["failures"].append("missing_app_cpu")
    if cpu:
        report["app_cpu_percent"] = {"count": len(cpu), "p95": cpu[(95 * len(cpu) - 1) // 100], "max": cpu[-1]}
    counts = {name: 0 for name, service in services.items() if service == "api"}
    # Compose strips the project prefix in logs, e.g. aiw-scale-42-api-1 becomes api-1.
    replicas = {"-".join(name.rsplit("-", 2)[-2:]): name for name in counts}
    waits = {"api": [], "worker": []}
    for container, event in log_events(lines):
        if event.get("event") == "request_completed":
            name = replicas.get(container, container)
            if name in counts:
                counts[name] += 1
        elif event.get("event") == "scale_pool_acquire":
            if report["driver_started_at"] <= event["timestamp"] <= report["driver_finished_at"]:
                waits[event["service"]].append(event["wait_ms"])
    report["api_requests_by_container"] = counts
    report["db_pool_wait_ms"] = {}
    for service, values in waits.items():
        if values:
            report["db_pool_wait_ms"][service] = latency_summary(values)
        else:
            report["failures"].append(f"missing_{service}_db_pool_wait")
    report["passed"] = not report["failures"]


def client_latency_checks(routes, web_routes, max_p95_ms, model_delays, completed_turn_ms,
                          turn_overheads, turn_overhead_ms):
    budgets = {route: max_p95_ms for route in ("progress", "conversation", "artifacts", "artifact_save")}
    budgets.update({route: 5000 for route in ("ready", "launch", "preflight", "study_entry", "task_2_launch")
                    if route in routes})
    budgets.update({route: max_p95_ms for route in ("debrief", "scoring_job", "self_assessment_get", "feedback_chat")
                    if route in routes})
    budgets.update({route: max_p95_ms for route in web_routes if route != "assistant_turn"})
    if model_delays:
        budgets["assistant_turn"] = latency_summary(model_delays)["p95_ms"] + turn_overhead_ms
    budget_latencies = {route: values["p95_ms"] for route, values in routes.items()}
    if completed_turn_ms:
        budget_latencies["assistant_turn"] = latency_summary(completed_turn_ms)["p95_ms"]
    failures = []
    for route, budget in budgets.items():
        if route in web_routes or route == "assistant_turn":
            if budget_latencies.get(route, math.inf) > budget:
                side = "client " if route in web_routes else ""
                failures.append(f"{route}: {side}p95 exceeds {budget} ms")
    if turn_overheads and latency_summary(turn_overheads)["p95_ms"] > turn_overhead_ms:
        failures.append(f"assistant_turn: p95 overhead exceeds {turn_overhead_ms} ms")
    return budgets, failures
