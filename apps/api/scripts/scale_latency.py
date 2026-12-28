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
    calls = defaultdict(list)
    requests = report["request_routes"]
    for _, event in log_events(lines):
        if event.get("event") == "scale_model_call":
            delay = event.get("delay_ms")
            if isinstance(delay, (int, float)) and math.isfinite(delay) and delay >= 0:
                calls[event.get("seed")].append(delay)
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
    if report.get("expected_outcomes", {}).get("completed_after_acceptance"):
        for turn in report["turns"]:
            if turn["outcome"] != "completed_after_acceptance":
                continue
            delays = calls[turn["seed"]]
            if not delays:
                report["failures"].append("missing_model_delay_measurement")
                continue
            turn.update(measurement_received=True, model_calls=len(delays), synthetic_delay_ms=sum(delays))
        check_assistant_turns(report)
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


def client_latency_checks(routes, web_routes, max_p95_ms):
    budgets = {route: max_p95_ms for route in ("progress", "conversation", "artifacts", "artifact_save")}
    budgets.update({route: 5000 for route in ("ready", "launch", "preflight", "study_entry", "task_2_launch")
                    if route in routes})
    budgets.update({route: max_p95_ms for route in ("debrief", "scoring_job", "self_assessment_get", "feedback_chat")
                    if route in routes})
    budgets.update({route: max_p95_ms for route in web_routes if route != "assistant_turn"})
    failures = [f"{route}: client p95 exceeds {budget} ms" for route, budget in budgets.items()
                if route in web_routes and routes.get(route, {}).get("p95_ms", math.inf) > budget]
    return budgets, failures


def check_assistant_turns(report):
    measured = [t for t in report["turns"] if t["measurement_received"]]
    completed = [t for t in measured if "elapsed_ms" in t]
    calls = Counter(str(t["model_calls"]) for t in measured)
    report["model_calls_per_turn"] = dict(calls)
    failures = report["failures"]
    if len({t["participant"] for t in completed}) != report["participants"]:
        failures.append("missing_measured_assistant_turn")
    if any(count != "2" for count in calls):
        failures.append("assistant_turn: expected one tool call and one answer")
    delays = [t["synthetic_delay_ms"] for t in completed]
    overheads = [max(0, t["elapsed_ms"] - t["synthetic_delay_ms"]) for t in completed]
    report["model_delay_ms"] = latency_summary(delays) if delays else None
    report["assistant_overhead_ms"] = latency_summary(overheads) if overheads else None
    if completed:
        limit = report["assistant_overhead_budget_ms"]
        budget = report["model_delay_ms"]["p95_ms"] + limit
        report["p95_budgets_ms"]["assistant_turn"] = budget
        if latency_summary([t["elapsed_ms"] for t in completed])["p95_ms"] > budget:
            side = "client " if "assistant_turn" in report["app_requests_by_route"] else ""
            failures.append(f"assistant_turn: {side}p95 exceeds {budget} ms")
        if report["assistant_overhead_ms"]["p95_ms"] > limit:
            failures.append(f"assistant_turn: p95 overhead exceeds {limit} ms")
    if failures:
        report["passed"] = False
