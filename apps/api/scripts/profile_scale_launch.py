"""Profile a synthetic launch in the resource-limited scale API image (#408)."""
from __future__ import annotations

import argparse
import cProfile
from functools import wraps
import json
import hashlib
import os
from pathlib import Path
import pstats
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import scale_workload as workload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--no-profile", action="store_true")
    args = parser.parse_args()
    from sqlalchemy import event
    from sqlalchemy.engine import Engine, make_url
    url = os.environ["AIW_DATABASE_URL"]
    assert (make_url(url).database or "").startswith("aiw_scale_")
    workload.configure(url)
    workload.install_provider()
    from app.main import app
    from fastapi.testclient import TestClient

    profile = cProfile.Profile()
    statements = []
    active = False

    def after(conn, cursor, statement, parameters, context, executemany):
        if active:
            statements.append({"sql": statement, "rows": max(0, cursor.rowcount)})

    def instrument(call):
        @wraps(call)
        def wrapped(*args, **kwargs):
            profile.enable()
            try:
                return call(*args, **kwargs)
            finally:
                profile.disable()
        return wrapped

    # These synchronous functions run in FastAPI's worker thread, not the client thread.
    from app.api.v1.endpoints import assessment_runs
    if not args.no_profile:
        assessment_runs.launch_assessment_session = instrument(assessment_runs.launch_assessment_session)
        assessment_runs.authenticated_launch = instrument(assessment_runs.authenticated_launch)
    event.listen(Engine, "after_cursor_execute", after)
    try:
        with TestClient(app) as client:
            tenant = json.loads(args.manifest.read_text())[0]["tenant_id"]
            participant = workload.enter(client, tenant)
            cpu, wall = time.process_time(), time.perf_counter()
            active = True
            workload.launch(client, participant)
            active = False
            cpu, wall = time.process_time() - cpu, time.perf_counter() - wall
    finally:
        event.remove(Engine, "after_cursor_execute", after)
    stats = pstats.Stats(profile) if not args.no_profile else None
    hotspots = [{"file": key[0], "line": key[1], "function": key[2],
                 "calls": value[1], "self_seconds": value[2], "cumulative_seconds": value[3]}
                for key, value in stats.stats.items()] if stats is not None else []
    selects = [s for s in statements if s["sql"].lstrip().upper().startswith("SELECT")]
    report = {"cpu_seconds": cpu, "wall_seconds": wall, "statement_count": len(statements),
              "select_rows": sum(s["rows"] for s in selects),
              "largest_reads": [{"sql_sha256": hashlib.sha256(s["sql"].encode()).hexdigest(), "rows": s["rows"]}
                                for s in sorted(selects, key=lambda s: s["rows"], reverse=True)[:10]],
              "top_self": sorted(hotspots, key=lambda s: s["self_seconds"], reverse=True)[:30],
              "top_cumulative": sorted(hotspots, key=lambda s: s["cumulative_seconds"], reverse=True)[:30]}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n")
    if stats is not None:
        profile.dump_stats(str(args.output.with_suffix(".prof")))
    print(json.dumps({k: report[k] for k in ("cpu_seconds", "wall_seconds", "statement_count", "select_rows")}))


if __name__ == "__main__":
    main()
