"""Capture runtime-role SQL and enforce plan and cardinality invariants (#406)."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from copy import deepcopy
import json
import os
import re
import hashlib
import traceback
from pathlib import Path
import sys
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import scale_workload as workload
from scripts.scale_read_checks import check_read, participant_read

# Catalogs are bounded by configured tenants/families/workers, not sessions.
BOUNDED_SCANS = {
    "organizations": "one row per configured tenant",
    "tenant_configs": "one row per configured tenant",
    "tenant_public_profiles": "one row per configured tenant",
    "task_families": "published instrument catalog",
    "case_specs": "published instrument catalog",
    "source_packs": "authored instrument catalog",
    "rubrics": "versioned instrument catalog",
    "assessment_runs": "configured batch catalog",
    "worker_heartbeats": "one row per worker",
    "admin_policies": "operator policy catalog",
    "tenant_databases": "one routing record per configured tenant",
    "job_dispatch_summary": "one scheduler record per configured tenant",
}
# Absolute ceilings leave small headroom; cross-size equality is the growth gate.
STATEMENT_BUDGETS = {
    "entry": 35, "launch": 130, "preflight": 365, "ready": 5,
    "progress": 60, "conversation": 52, "artifacts": 15,
    "assistant_turn": 330, "artifact_save": 48, "submit": 175,
    # #433 fingerprint reads add 4, 4, and 5 statements to changed responses.
    "scoring_job_status": 16, "score_job": 335, "self_assessment_get": 22,
    "self_assessment_post": 24, "debrief": 46, "feedback_chat_get": 24,
    "feedback_chat_post": 46, "feedback_chat_worker": 60, "task_2_launch": 250,
    "staff_run": 95, "staff_sessions": 35, "staff_cohorts": 130,
}
MAX_SELECT_ROWS = 500
MAX_SHARED_BLOCKS = 1000
BUFFER_GROWTH_FLOOR = 8
# One non-HOT insert per index of assessment_participants (widest: 14 indexes),
# at about 4 blocks each, rounded up.
WRITE_BUFFER_GROWTH_ALLOWANCE = 64
# #425 linear staff maximum: 6.921 blocks/staff-tenant session; ceil(1.5x) = 11.
STAFF_SHARED_BLOCKS_PER_SESSION = 11
STAFF_BUFFER_ROUTES = ("staff_run", "staff_sessions", "staff_cohorts")
EXPECTED_FAILURES = [
    {"issue": "#405", "route": route,
     "kinds": ["rows", "seq_scan"],
     "reason": reason}
    for route, reason in (
        ("staff_run", "#405 batches reads but assessment_runs.py:_dashboard_runtime still scans all run events/jobs"),
        ("staff_sessions", "#405 employer_read_models.py:_reportable_sessions still returns all tenant sessions"),
        ("staff_cohorts", "#405 employer_read_models.py:_cohort_counts still aggregates all tenant sessions"),
    )
] + [
    {"issue": "#425", "route": route, "kinds": ["buffers", "buffer_growth"],
     "max_blocks_per_session": STAFF_SHARED_BLOCKS_PER_SESSION,
     "reason": "Known linear staff reads remain within the per-session buffer budget"}
    for route in STAFF_BUFFER_ROUTES
]


def add_failure(report, route, kind, detail, **evidence):
    failure = {"route": route, "kind": kind, "detail": detail, **evidence}
    expected = next((item for item in EXPECTED_FAILURES
                     if item["route"] == route and kind in item["kinds"]), None)
    if expected and kind in {"buffers", "buffer_growth"}:
        blocks = evidence.get("shared_blocks")
        if blocks is None or blocks > report["staff_tenant_sessions"] * STAFF_SHARED_BLOCKS_PER_SESSION:
            expected = None
    if expected:
        report["expected_failures"].append({**failure, "issue": expected["issue"]})
    else:
        report["failures"].append(failure)


def compare_counts(report, baseline):
    if baseline["sessions"] != 2000 or report["sessions"] != 20000:
        add_failure(report, "comparison", "invariance", "Require 2k baseline and 20k report")
        return
    for name in set(baseline["endpoints"]) | set(report["endpoints"]):
        small = baseline["endpoints"].get(name, {}).get("statement_count")
        large = report["endpoints"].get(name, {}).get("statement_count")
        if small != large or small is None:
            add_failure(report, name, "invariance", f"Statement count changed: {small} -> {large}")
        sizes, table_sizes = [], []
        for run in (baseline, report):
            buffers, tables = {}, {}
            for statement in run["endpoints"].get(name, {}).get("statements", []):
                if "plan" in statement:
                    key = (statement["sql_sha256"], statement["source"], statement.get("plan_mode", "custom"))
                    plan = statement["plan"]
                    total = shared_blocks(plan)
                    # InitPlan/CTE work can also be included in the Outer child.
                    inputs = (min(total, sum(shared_blocks(child) for child in plan.get("Plans", [])))
                              if plan.get("Node Type") == "ModifyTable" else total)
                    work = {"total": total, "input": inputs, "own": total - inputs}
                    previous = buffers.get(key, {})
                    buffers[key] = {part: max(previous.get(part, 0), blocks) for part, blocks in work.items()}
                    for table, metrics in statement.get("table_work", {}).items():
                        if table not in BOUNDED_SCANS:
                            for metric, value in metrics.items():
                                table_key = (*key, table, metric)
                                tables[table_key] = max(tables.get(table_key, 0), value)
            sizes.append(buffers)
            table_sizes.append(tables)
        for key in sizes[0].keys() | sizes[1].keys():
            small_work, large_work = (size.get(key) for size in sizes)
            evidence = {"sql_sha256": key[0], "source": key[1]}
            if key[2] == "generic":
                evidence["plan_mode"] = "generic"
            if name in STAFF_BUFFER_ROUTES:
                # Current SQL shapes account for replaced baseline shapes at the same source.
                if large_work is None and any((source, mode) == key[1:] for _, source, mode in sizes[1]):
                    continue
                if small_work is None:
                    matches = [work for (_, source, mode), work in sizes[0].items() if (source, mode) == key[1:]]
                    if matches:
                        small_work = {part: max(work[part] for work in matches) for part in matches[0]}
            if small_work is None or large_work is None:
                add_failure(report, name, "buffer_growth", "Missing matching statement plan", **evidence)
                continue
            evidence["shared_blocks"] = large_work["total"]
            if large_work["input"] > max(BUFFER_GROWTH_FLOOR, small_work["input"] * 2):
                add_failure(report, name, "buffer_growth",
                            f"Shared blocks grew: {small_work['input']} -> {large_work['input']}", **evidence)
            if large_work["own"] > max(small_work["own"] + WRITE_BUFFER_GROWTH_ALLOWANCE, small_work["own"] * 2):
                add_failure(report, name, "buffer_growth",
                            f"ModifyTable exclusive shared blocks grew: {small_work['own']} -> {large_work['own']}", **evidence)
        for (sql_hash, source, mode, table, metric), large in table_sizes[1].items():
            small = table_sizes[0].get((sql_hash, source, mode, table, metric), 0)
            if large > 2 * small:
                add_failure(report, name, "table_work_growth", f"{table} {metric} grew: {small} -> {large}",
                            sql_sha256=sql_hash, source=source, plan_mode=mode)
    for read, checks in report.get("participant_reads", {}).items():
        small = baseline.get("participant_reads", {}).get(read, {}).get("peak_node_work", {})
        for mode, work in checks["peak_node_work"].items():
            if mode not in small or work > 2 * small[mode]:
                add_failure(report, read, "node_work_growth", f"Peak node work grew: {small.get(mode)} -> {work}",
                            plan_mode=mode)
    report["invariance_checked"] = True


def plan_failures(plan):
    failures = []
    if shared_blocks(plan) > MAX_SHARED_BLOCKS:
        failures.append(("buffers", f"Shared blocks exceed {MAX_SHARED_BLOCKS}: {shared_blocks(plan)}"))
    for node in nodes(plan):
        table = node.get("Relation Name")
        if table in BOUNDED_SCANS:
            continue
        rows = node.get("Actual Rows", 0) * node.get("Actual Loops", 1)
        removed = node.get("Rows Removed by Filter", 0) * node.get("Actual Loops", 1)
        if max(rows, removed) > MAX_SELECT_ROWS:
            failures.append(("rows", f"{table or node['Node Type']}: rows={rows}, removed={removed}"))
        if node["Node Type"] in {"Seq Scan", "Parallel Seq Scan"}:
            failures.append(("seq_scan", f"Sequential scan on {table}"))
    return failures


def shared_blocks(plan):
    # The top node already includes child work. Summing nodes double-counts it.
    return plan.get("Shared Hit Blocks", 0) + plan.get("Shared Read Blocks", 0)


def nodes(plan):
    yield plan
    for child in plan.get("Plans", []):
        yield from nodes(child)


def peak_node_work(plan):
    # Bitmap index rows count TIDs, including dead versions. Use heap work;
    # shared-block gates still cover index traversal cost.
    return max((
        max(node.get("Actual Rows", 0), node.get("Rows Removed by Filter", 0),
            node.get("Rows Removed by Index Recheck", 0))
        * node.get("Actual Loops", 1) for node in nodes(plan)
        if node.get("Relation Name") not in BOUNDED_SCANS
        and node["Node Type"] != "Bitmap Index Scan"
    ), default=0)


def safe_plan(plan):
    # PostgreSQL embeds bound values in Filter/Index Cond/Output. Keep structure
    # and measurements only, so neither report serializes parameter values.
    keep = {"Node Type", "Relation Name", "Index Name", "Actual Startup Time", "Actual Total Time",
            "Actual Rows", "Actual Loops", "Plan Rows", "Shared Hit Blocks", "Shared Read Blocks",
            "Temp Read Blocks", "Temp Written Blocks", "Rows Removed by Filter", "Rows Removed by Index Recheck"}
    result = {k: v for k, v in plan.items() if k in keep}
    if "Plans" in plan:
        result["Plans"] = [safe_plan(p) for p in plan["Plans"]]
    return result


def table_work(conn):
    from sqlalchemy import text
    # Tables without indexes report NULL for idx_tup_fetch.
    return {row.relname: {metric: getattr(row, metric) or 0 for metric in ("seq_scan", "seq_tup_read", "idx_tup_fetch")}
            for row in conn.execute(text("SELECT relname, seq_scan, seq_tup_read, idx_tup_fetch "
                                         "FROM pg_stat_xact_user_tables"))}


def explain_statement(engine, item, *, generic=False):
    from sqlalchemy import text
    with engine.connect() as conn:
        transaction = conn.begin()
        prepared = False
        try:
            for key, value in item["settings"].items():
                conn.execute(text("SELECT set_config(:key, :value, true)"), {"key": key, "value": value})
            conn.execute(text("SET LOCAL statement_timeout = '30s'"))
            before = table_work(conn) if item["sql"].lstrip().upper().startswith(("WITH", "UPDATE", "DELETE")) else {}
            if generic:
                from psycopg import ClientCursor
                parameters, values = item["parameters"], []

                class Bindings(dict):
                    def __missing__(self, key):
                        values.append(parameters[key])
                        self[key] = f"${len(values)}"
                        return self[key]

                # Captured SQLAlchemy SQL uses pyformat. Substitute parameter
                # positions only; ClientCursor quotes the values in EXECUTE.
                if isinstance(parameters, dict):
                    sql = item["sql"] % Bindings()
                else:
                    values = list(parameters or ())
                    sql = item["sql"] % tuple(f"${i + 1}" for i in range(len(values)))
                conn.execute(text("SET LOCAL plan_cache_mode = force_generic_plan"))
                with ClientCursor(conn.connection.driver_connection) as cursor:
                    cursor.execute("PREPARE scale_gate_read AS " + sql)
                    prepared = True
                    arguments = "(" + ", ".join(["%s"] * len(values)) + ")" if values else ""
                    cursor.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) EXECUTE scale_gate_read" + arguments,
                                   values or None)
                    plan = cursor.fetchone()[0][0]
            else:
                plan = conn.exec_driver_sql("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + item["sql"],
                                           item["parameters"]).scalar_one()[0]
            if any(node["Node Type"] == "ModifyTable" for node in nodes(plan["Plan"])):
                # Transaction-local counters include AFTER-trigger reads absent from EXPLAIN nodes.
                plan["table_work"] = {}
                for table, metrics in table_work(conn).items():
                    delta = {metric: value - before.get(table, {}).get(metric, 0) for metric, value in metrics.items()}
                    if any(delta.values()):
                        plan["table_work"][table] = delta
            return plan
        finally:
            transaction.rollback()
            # psycopg's rollback sends DEALLOCATE ALL when it holds auto-prepared statements.
            if prepared and conn.exec_driver_sql(
                    "SELECT 1 FROM pg_prepared_statements WHERE name = 'scale_gate_read'").first():
                conn.exec_driver_sql("DEALLOCATE scale_gate_read")


def check_runtime_role(conn):
    from sqlalchemy import text
    role = conn.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname=current_user")).one()
    if any(role):
        raise RuntimeError("Plan gate requires a non-superuser runtime role without BYPASSRLS")
    if not conn.execute(text("SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE relname='sessions'")).scalar_one():
        raise RuntimeError("Plan gate requires forced RLS")
    if conn.execute(text("SELECT count(*) FROM sessions")).scalar_one() != 0:
        raise RuntimeError("RLS must fail closed without a tenant")


def check_cross_tenant(client, paths, headers):
    for path in paths:
        if client.get(path, headers=headers).status_code != 404:
            raise RuntimeError("Cross-tenant read did not return 404")


def run_gate(database_url: str, manifest: Path, output: Path, time_budget_ms: float = 50,
             baseline: Path | None = None):
    from sqlalchemy import create_engine, event
    from sqlalchemy.engine import Engine
    from sqlalchemy.pool import NullPool
    from scripts.seed_scale import validate_target
    validate_target(database_url)
    if time_budget_ms <= 0:
        raise ValueError("SQL time budget must be positive")
    seed = json.loads((manifest.parent / "seed.json").read_text())
    if seed["sessions"] != 2000 and baseline is None:
        raise ValueError("Require --baseline 2k plans.json whenever sessions is not 2000")
    arrival = json.loads(manifest.read_text())[0]
    staff_tenant_sessions = seed["sessions_by_tenant"][arrival["tenant_id"]]
    workload.configure(database_url)
    os.environ["AIW_SKIP_STARTUP_PROBE"] = "false"
    from app.main import app
    from fastapi.testclient import TestClient
    workload.install_provider()
    explain_engine = create_engine(database_url, poolclass=NullPool)
    with explain_engine.connect() as conn:
        check_runtime_role(conn)
    report = {"sessions": seed["sessions"], "staff_tenant_sessions": staff_tenant_sessions,
              "time_budget_ms": time_budget_ms, "max_node_rows": MAX_SELECT_ROWS,
              "max_shared_blocks": MAX_SHARED_BLOCKS, "buffer_growth_floor": BUFFER_GROWTH_FLOOR,
              "buffer_growth_ratio": 2,
              "bounded_scan_allowlist": BOUNDED_SCANS, "expected_failure_allowlist": EXPECTED_FAILURES,
              "endpoints": {}, "failures": [], "expected_failures": [], "invariance_checked": False,
              "latency_observations": [], "participant_reads": {},
              "routing_cache": "cold per operation; fixed cache clock during the operation"}
    active, failed_route, captured, count = None, None, {}, 0

    def begin(conn):
        conn.info["scale_settings"] = {}

    def before(conn, cursor, statement, parameters, context, executemany):
        nonlocal count
        if active is not None and conn.engine is not explain_engine:
            count += 1
            context._scale_capture = {
                "sql": statement, "parameters": deepcopy(parameters),
                "settings": dict(conn.info.get("scale_settings", {})), "started": time.perf_counter(),
            }

    def after(conn, cursor, statement, parameters, context, executemany):
        if conn.engine is explain_engine:
            return
        item = getattr(context, "_scale_capture", None)
        if item is not None:
            item["elapsed_ms"] = (time.perf_counter() - item["started"]) * 1000
        # Discover every app.* setting from the executed setter, including bound
        # setting names. Read its actual value, not the principal's approximation.
        if "set_config" in statement.lower() or statement.lstrip().upper().startswith(("SET ", "RESET ")):
            names = set(re.findall(r"app\.[a-z_]+", statement))
            values = parameters.values() if isinstance(parameters, dict) else parameters
            names.update(v for v in values if isinstance(v, str) and re.fullmatch(r"app\.[a-z_]+", v))
            settings = conn.info.setdefault("scale_settings", {})
            with conn.connection.driver_connection.cursor() as probe:
                for name in names:
                    probe.execute("SELECT current_setting(%s, true)", (name,))
                    settings[name] = probe.fetchone()[0] or ""
        if item is None:
            return
        item["returned_rows"] = max(0, cursor.rowcount)
        # Aggregate repetitions, but retain the highest-row/slowest sample for
        # EXPLAIN. Counts include every execution, including staff N+1 reads.
        key = (statement, tuple(sorted(item["settings"].items())))
        prior = captured.get(key)
        if prior is None:
            frames = [f for f in traceback.extract_stack() if "/apps/api/app/" in f.filename]
            item["source"] = (frames[-1].filename.split("/apps/api/")[-1] + ":" + str(frames[-1].lineno)) if frames else "scripts"
            item["participant_read"] = participant_read(statement, frames)
            item["executions"] = 1
            captured[key] = item
        else:
            item["source"] = prior["source"]
            item["participant_read"] = prior["participant_read"]
            item["executions"] = prior["executions"] + 1
            if (item["returned_rows"], item["elapsed_ms"]) > (prior["returned_rows"], prior["elapsed_ms"]):
                captured[key] = item
            else:
                prior["executions"] += 1

    @contextmanager
    def measure(name):
        nonlocal active, failed_route, captured, count
        from app.db.tenant_config import clear_tenant_isolation_cache

        clear_tenant_isolation_cache()
        captured, count, active = {}, 0, name
        try:
            # EXPLAIN/replay and host contention must not turn TTL expiry into
            # apparent query growth. Include one real cold routing lookup.
            with patch("app.db.tenant_config.monotonic", return_value=0):
                yield
        except Exception:
            failed_route = name
            raise
        finally:
            active = None
            endpoint = {"statement_count": count, "statement_ceiling": STATEMENT_BUDGETS[name], "statements": []}
            report["endpoints"][name] = endpoint
            if count > STATEMENT_BUDGETS[name]:
                add_failure(report, name, "statement_count", f"{count} exceeds {STATEMENT_BUDGETS[name]}")
            for item in captured.values():
                statement = item["sql"]
                entry = {"sql_sha256": hashlib.sha256(statement.encode()).hexdigest(),
                         "operation": statement.split()[0], "source": item["source"],
                         "elapsed_ms": item["elapsed_ms"], "executions": item["executions"],
                         "returned_rows": item["returned_rows"], "setting_names": sorted(item["settings"])}
                endpoint["statements"].append(entry)
                evidence = {"source": item["source"], "sql_sha256": entry["sql_sha256"]}
                if item["elapsed_ms"] > time_budget_ms:
                    report["latency_observations"].append({"route": name, "phase": "SQL", **evidence})
                if not statement.lstrip().upper().startswith(("SELECT", "WITH", "UPDATE", "DELETE")):
                    continue
                for mode in (("custom", "generic") if statement.lstrip().upper().startswith(("SELECT", "WITH")) else ("custom",)):
                    if mode == "generic":
                        entry = {key: entry[key] for key in ("sql_sha256", "operation", "source", "setting_names")}
                        endpoint["statements"].append(entry)
                    entry["plan_mode"] = evidence["plan_mode"] = mode
                    try:
                        plan = explain_statement(explain_engine, item, generic=mode == "generic")
                    except Exception as exc:
                        add_failure(report, name, "explain_error", type(exc).__name__, **evidence)
                        continue
                    entry["execution_ms"] = plan["Execution Time"]
                    entry["plan"] = safe_plan(plan["Plan"])
                    entry["trigger_ms"] = sum(trigger["Time"] for trigger in plan.get("Triggers", []))
                    write = any(node["Node Type"] == "ModifyTable" for node in nodes(plan["Plan"]))
                    if write:
                        entry["table_work"] = plan["table_work"]
                        for table, metrics in entry["table_work"].items():
                            if table not in BOUNDED_SCANS and metrics["seq_scan"]:
                                add_failure(report, name, "seq_scan", f"Sequential scan on {table} during write", **evidence)
                    evidence["shared_blocks"] = entry["shared_blocks"] = shared_blocks(plan["Plan"])
                    session_count = report["staff_tenant_sessions"] if name in STAFF_BUFFER_ROUTES else report["sessions"]
                    entry["blocks_per_session"] = entry["shared_blocks"] / session_count
                    for kind, detail in plan_failures(plan["Plan"]):
                        add_failure(report, name, kind, detail, **evidence)
                    if plan["Execution Time"] > time_budget_ms:
                        report["latency_observations"].append({"route": name, "phase": "EXPLAIN", **evidence})
                    if not name.startswith("staff_") and item["participant_read"]:
                        read = item["participant_read"]
                        checks = report["participant_reads"].setdefault(read, {
                            "samples": 0, "positive": False, "response_equal": True,
                            "cross_tenant_denied": True, "peak_node_work": {}, "plan_failures": [],
                        })
                        checks["samples"] += 1
                        checks["plan_failures"].extend(plan_failures(plan["Plan"]))
                        checks["peak_node_work"][mode] = max(checks["peak_node_work"].get(mode, 0), peak_node_work(plan["Plan"]))
                        if mode == "custom":
                            result = check_read(explain_engine, item)
                            checks["positive"] |= result["positive"]
                            for field in ("response_equal", "cross_tenant_denied"):
                                checks[field] &= result[field]
                                if not result[field]:
                                    add_failure(report, name, field, read, **evidence)
                    if write:
                        break

    event.listen(Engine, "begin", begin)
    event.listen(Engine, "before_cursor_execute", before)
    event.listen(Engine, "after_cursor_execute", after)
    try:
        with TestClient(app) as client:
            with measure("entry"):
                participant = workload.enter(client, arrival["tenant_id"])
            with measure("launch"):
                row = workload.launch(client, participant)
            with measure("preflight"):
                row = workload.prepare(client, row)
            with measure("ready"):
                workload.request(client, "GET", "/v1/meta/ready")
            for _ in range(4):
                workload.turn(client, row)
                workload.save(client, row)
            root = f"/v1/sessions/{row['session_id']}"
            assessment = f"/v1/assessment-sessions/{row['session_id']}"
            for name in ("progress", "conversation", "artifacts"):
                with measure(name):
                    workload.request(client, "GET", root + f"/workspace/{name}", headers=row["headers"])
            with measure("assistant_turn"):
                workload.turn(client, row)
            with measure("artifact_save"):
                workload.save(client, row)
            with measure("submit"):
                workload.submit(client, row)
            with measure("scoring_job_status"):
                workload.request(client, "GET", root + "/scoring-job", headers=row["headers"])
            with measure("self_assessment_get"):
                workload.request(client, "GET", assessment + "/self-assessment", headers=row["headers"])
            with measure("self_assessment_post"):
                workload.self_assessment(client, row)
            with measure("score_job"):
                workload.score(row)
            with measure("debrief"):
                workload.debrief(client, row)
            with measure("feedback_chat_get"):
                workload.request(client, "GET", root + "/feedback-chat", headers=row["headers"])
            with measure("feedback_chat_post"):
                workload.feedback_chat(client, row)
            with measure("feedback_chat_worker"):
                workload.score(row)
            with measure("task_2_launch"):
                task2 = workload.next_task(client, row)
                if task2["session_id"] == row["session_id"]:
                    raise RuntimeError("Task 2 reused the Task 1 session")
            foreign_headers = workload.candidate_headers(row["candidate_id"], "scale-1")
            check_cross_tenant(client, (root, root + "/workspace/progress", assessment + "/debrief", root + "/feedback-chat"), foreign_headers)
            report["cross_tenant_passed"] = True
            from app.core.security import issue_access_token
            staff = {"Authorization": "Bearer " + issue_access_token(
                role="admin", user_id="scale-owner", tenant_id=arrival["tenant_id"], expires_in_seconds=86400).access_token}
            for name, path in (("staff_run", f"/v1/assessment-runs/{arrival['run_id']}"),
                               ("staff_sessions", "/v1/employer/candidates"), ("staff_cohorts", "/v1/employer/cohorts")):
                with measure(name):
                    workload.request(client, "GET", path, headers=staff)
    except Exception as exc:
        evidence = {}
        if isinstance(exc, workload.HTTPStatusMismatch):
            evidence = {"operation": exc.method, "http_status": exc.status_code,
                        "expected_status": exc.expected_status}
        add_failure(report, failed_route or active or "lifecycle", "lifecycle", type(exc).__name__, **evidence)
    finally:
        event.remove(Engine, "begin", begin)
        event.remove(Engine, "before_cursor_execute", before)
        event.remove(Engine, "after_cursor_execute", after)
        explain_engine.dispose()
        if baseline is not None:
            compare_counts(report, json.loads(baseline.read_text()))
        for missing in set(STATEMENT_BUDGETS) - set(report["endpoints"]):
            add_failure(report, missing, "missing_route", "Route was not measured")
        report["passed"] = not report["failures"]
        output.mkdir(parents=True, exist_ok=True)
        (output / "plans.json").write_text(json.dumps(report, indent=2) + "\n")
        lines = [f"Passed: {report['passed']}", "", "| Path | Statements | Ceiling |", "| --- | ---: | ---: |"]
        lines += [f"| {name} | {e['statement_count']} | {e['statement_ceiling']} |" for name, e in report["endpoints"].items()]
        lines += ["", f"Staff statement buffers ({report['staff_tenant_sessions']} seeded sessions in the staff tenant)", "",
                  "| Path | Source | SQL hash | plan_mode | Shared blocks | Blocks/session |", "| --- | --- | --- | --- | ---: | ---: |"]
        for name, endpoint in report["endpoints"].items():
            if name.startswith("staff_"):
                for statement in endpoint["statements"]:
                    blocks = statement.get("shared_blocks", "not explained")
                    per_session = (f"{statement['blocks_per_session']:.6f}"
                                   if "blocks_per_session" in statement else "not explained")
                    lines.append(f"| {name} | {statement['source']} | {statement['sql_sha256']} | {statement.get('plan_mode', 'not explained')} | {blocks} | {per_session} |")
        for label in ("expected_failure_allowlist", "expected_failures", "failures", "latency_observations"):
            lines += ["", label, "", *[json.dumps(f) for f in report[label]]]
        (output / "plans.md").write_text("\n".join(lines) + "\n")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=Path(os.environ.get("AIW_SCALE_MANIFEST", "output/db-scale/participants.json")))
    parser.add_argument("--output", type=Path, default=Path(os.environ.get("AIW_SCALE_OUTPUT", "output/db-scale")))
    parser.add_argument("--baseline", type=Path, default=os.environ.get("AIW_SCALE_BASELINE"))
    args = parser.parse_args()
    report = run_gate(os.environ["AIW_SCALE_DB_URL"], args.manifest, args.output,
                      float(os.environ.get("AIW_SCALE_SQL_BUDGET_MS", "50")), args.baseline)
    print(json.dumps({"passed": report["passed"], "failures": report["failures"], "expected_failures": report["expected_failures"]}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
