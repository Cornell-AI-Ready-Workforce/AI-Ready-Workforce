"""Evaluate PostgreSQL plan work and retain only non-sensitive measurements."""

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
MAX_SELECT_ROWS = 500
MAX_SHARED_BLOCKS = 1000


# The scale fixture has two tenants, each with one assignment and at most one copy.
SCENARIO_CATALOGS = ("scenario_assignments", "scenario_copies")


def plan_failures(plan, scenario_rows=None):
    failures = []
    read_only = not any(n["Node Type"] == "ModifyTable" for n in nodes(plan))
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
            if read_only and scenario_rows and table in SCENARIO_CATALOGS:
                # Keep row, buffer and growth checks. No exemption for writes or missing scale evidence.
                size = scenario_rows.get(table)
                per_scan = node.get("Actual Rows", 0) + node.get("Rows Removed by Filter", 0)
                if size is not None and per_scan <= size <= 2 and rows + removed <= MAX_SELECT_ROWS:
                    continue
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
