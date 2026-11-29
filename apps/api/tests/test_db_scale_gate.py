"""Opt-in production-cardinality gate; isolated from the normal tiny-row fixture DB."""
import os
import json
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("node", [
    {"Node Type": "Index Scan", "Relation Name": "sessions", "Actual Rows": 100, "Actual Loops": 6},
    {"Node Type": "Index Scan", "Relation Name": "sessions", "Actual Rows": 1,
     "Actual Loops": 2, "Rows Removed by Filter": 300},
    {"Node Type": "Sort", "Actual Rows": 501, "Actual Loops": 1},
])
def test_plan_gate_rejects_work_hidden_below_a_limit(node):
    from scripts.scale_plans import plan_failures
    plan = {"Node Type": "Limit", "Actual Rows": 1, "Actual Loops": 1, "Plans": [node]}
    assert plan_failures(plan)
    node.update({"Actual Rows": 1, "Actual Loops": 1, "Rows Removed by Filter": 0})
    assert not plan_failures(plan)


@pytest.mark.parametrize("field", [
    "Actual Rows", "Rows Removed by Filter", "Rows Removed by Index Recheck", "Actual Loops",
])
def test_participant_node_work_rejects_growing_heap_work_below_a_limit(field):
    from scripts.scale_plans import peak_node_work
    plans = [{"Node Type": "Limit", "Actual Rows": 1, "Actual Loops": 1, "Plans": [
        {"Node Type": "Bitmap Heap Scan", "Relation Name": "assessment_participants",
         "Actual Rows": 1, "Actual Loops": 1, field: size // 1000, "Plans": [
            {"Node Type": "Bitmap Index Scan", "Actual Rows": 2, "Actual Loops": 1},
        ]},
    ]} for size in (2000, 20000)]
    small, large = (peak_node_work(plan) for plan in plans)
    assert small == 2
    assert large == 20
    assert large > 2 * small


def test_statement_invariance_rejects_participant_and_staff_growth():
    from scripts.scale_plans import compare_counts
    small = {"sessions": 2000, "endpoints": {"launch": {"statement_count": 100},
             "staff_run": {"statement_count": 2000}}}
    large = {"sessions": 20000, "endpoints": {"launch": {"statement_count": 101},
             "staff_run": {"statement_count": 20000}}, "failures": [], "expected_failures": []}
    compare_counts(large, small)
    assert {item["route"] for item in large["failures"]} == {"launch", "staff_run"}
    assert not large["expected_failures"]


def test_explain_replays_all_settings_and_rolls_back_update_and_delete():
    from sqlalchemy import text
    from app.db.session import engine
    from scripts.scale_plans import explain_statement, nodes
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE scale_replay_probe (value text)"))
        conn.execute(text("INSERT INTO scale_replay_probe VALUES ('original')"))
    try:
        for statement in (
            "UPDATE scale_replay_probe SET value='changed' WHERE current_setting('app.assessment_launch_token_hash')=%(token)s RETURNING value",
            "DELETE FROM scale_replay_probe WHERE current_setting('app.extra_scope')=%(token)s RETURNING value",
        ):
            plan = explain_statement(engine, {"sql": statement, "parameters": {"token": "private-test-value"},
                "settings": {"app.assessment_launch_token_hash": "private-test-value", "app.extra_scope": "private-test-value"}})
            assert max(node["Actual Rows"] for node in nodes(plan["Plan"])) == 1
            with engine.connect() as conn:
                assert conn.execute(text("SELECT value FROM scale_replay_probe")).scalar_one() == "original"
                assert conn.execute(text("SELECT current_setting('app.extra_scope', true)")).scalar_one() in (None, "")
    finally:
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE scale_replay_probe"))


def test_plan_report_keeps_scan_evidence_without_bound_values():
    from scripts.scale_plans import safe_plan
    plan = {"Node Type": "Nested Loop", "Actual Rows": 1, "Plans": [
        {"Node Type": "Index Scan", "Relation Name": "sessions", "Index Name": "sessions_pkey",
         "Actual Rows": 1, "Rows Removed by Index Recheck": 20,
         "Shared Hit Blocks": 2, "Filter": "candidate_id = 'private-value'",
         "Index Cond": "id = 'private-value'", "Output": ["'private-value'"]},
    ]}
    report = safe_plan(plan)
    assert "private-value" not in json.dumps(report)
    assert report["Plans"][0] == {
        "Node Type": "Index Scan", "Relation Name": "sessions", "Index Name": "sessions_pkey",
        "Actual Rows": 1, "Shared Hit Blocks": 2, "Rows Removed by Index Recheck": 20,
    }


def test_index_condition_buffer_growth_fails_despite_constant_rows_and_statements():
    from sqlalchemy import text
    from app.db.session import engine
    from scripts.scale_plans import compare_counts, plan_failures, safe_plan

    reports = []
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE scale_index_probe (tenant_id int, created_at int, id int)"))
        conn.execute(text("CREATE INDEX ON scale_index_probe (tenant_id, created_at, id)"))
        for size in (2000, 20000):
            conn.execute(text("TRUNCATE scale_index_probe"))
            conn.execute(text("INSERT INTO scale_index_probe SELECT 1, n, n FROM generate_series(1, :n) n"), {"n": size})
            conn.execute(text("ANALYZE scale_index_probe"))
            conn.execute(text("SET LOCAL enable_seqscan = off"))
            plan = conn.execute(text("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT * FROM scale_index_probe WHERE tenant_id=1 AND id=-1")).scalar_one()[0]["Plan"]
            assert plan["Actual Rows"] == 0
            assert not plan_failures(plan)
            reports.append({"sessions": size, "endpoints": {"probe": {"statement_count": 1, "statements": [
                {"sql_sha256": "probe", "source": "probe", "plan": safe_plan(plan)},
            ]}}, "failures": [], "expected_failures": []})
        conn.execute(text("DROP TABLE scale_index_probe"))
    compare_counts(reports[1], reports[0])
    assert [f["kind"] for f in reports[1]["failures"]] == ["buffer_growth"]


def test_buffer_comparison_uses_statement_identity_and_total_shared_blocks():
    from copy import deepcopy
    from scripts.scale_plans import compare_counts, plan_failures
    small = {"sessions": 2000, "endpoints": {"probe": {"statement_count": 2, "statements": [
        {"sql_sha256": "same", "source": "a:1", "plan": {"Shared Hit Blocks": 9}},
        {"sql_sha256": "same", "source": "b:1", "plan": {"Shared Read Blocks": 78}},
    ]}}}
    large = deepcopy(small)
    large.update(sessions=20000, failures=[], expected_failures=[])
    large["endpoints"]["probe"]["statements"].reverse()
    large["endpoints"]["probe"]["statements"][1]["plan"] = {"Shared Hit Blocks": 39, "Shared Read Blocks": 39}
    compare_counts(large, small)
    assert [(f["kind"], f["source"]) for f in large["failures"]] == [("buffer_growth", "a:1")]
    large["failures"].clear()
    large["endpoints"]["probe"]["statements"][1]["plan"] = {"Shared Read Blocks": 18}
    compare_counts(large, small)
    assert not large["failures"]
    assert plan_failures({"Node Type": "Index Scan", "Actual Rows": 1, "Shared Hit Blocks": 1001})


@pytest.mark.parametrize("node_type,small_input,large_input,small_own,large_own,failed", [
    pytest.param("ModifyTable", 6, 6, 22, 86, False, id="own-additive-boundary"),
    pytest.param("ModifyTable", 6, 6, 22, 87, True, id="own-above-additive-boundary"),
    pytest.param("ModifyTable", 6, 6, 80, 160, False, id="own-ratio-boundary"),
    pytest.param("ModifyTable", 6, 6, 80, 161, True, id="own-above-ratio-boundary"),
    pytest.param("ModifyTable", 3, 8, 22, 22, False, id="input-floor"),
    pytest.param("ModifyTable", 3, 9, 22, 22, True, id="input-above-floor"),
    pytest.param("Limit", 6, 6, 22, 69, True, id="read-no-write-allowance"),
    pytest.param("Limit", 3, 8, 0, 0, False, id="read-floor"),
    pytest.param("Limit", 3, 9, 0, 0, True, id="read-above-floor"),
    pytest.param("Limit", 20, 40, 0, 0, False, id="read-ratio-boundary"),
    pytest.param("Limit", 20, 41, 0, 0, True, id="read-above-ratio-boundary"),
])
def test_buffer_growth_separates_write_inputs_and_index_maintenance(
    node_type, small_input, large_input, small_own, large_own, failed,
):
    from scripts.scale_plans import compare_counts
    reports = []
    for size, inputs, own in ((2000, small_input, small_own), (20000, large_input, large_own)):
        # Child totals include their descendants; count each input subtree once.
        plan = {"Node Type": node_type, "Shared Hit Blocks": own, "Shared Read Blocks": inputs,
                "Plans": [{"Node Type": "Index Scan", "Shared Read Blocks": blocks, "Plans": [
                    {"Node Type": "Result", "Shared Read Blocks": blocks},
                ]} for blocks in (inputs // 2, inputs - inputs // 2)]}
        reports.append({"sessions": size, "endpoints": {"submit": {"statement_count": 1, "statements": [
            {"sql_sha256": "probe", "source": "probe:1", "plan": plan},
        ]}}, "failures": [], "expected_failures": []})
    compare_counts(reports[1], reports[0])
    assert reports[1]["invariance_checked"]
    assert not reports[1]["expected_failures"]
    assert len(reports[1]["failures"]) == int(failed)
    if failed:
        failure = reports[1]["failures"][0]
        assert isinstance(failure["detail"], str) and failure["detail"]
        assert {key: value for key, value in failure.items() if key != "detail"} == {
            "route": "submit", "kind": "buffer_growth", "source": "probe:1",
            "sql_sha256": "probe", "shared_blocks": large_input + large_own,
        }


@pytest.mark.parametrize("large_total,large_child,failed", [
    pytest.param(300, 170, True, id="total-triples"),
    pytest.param(100, 90, False, id="total-flat"),
])
def test_modify_table_overlapping_initplan_uses_total_growth(large_total, large_child, failed):
    from scripts.scale_plans import compare_counts
    reports = []
    for size, total, child in ((2000, 100, 90), (20000, large_total, large_child)):
        # The Outer child includes the lazily executed InitPlan's blocks.
        plan = {"Node Type": "ModifyTable", "Shared Hit Blocks": total, "Plans": [
            {"Node Type": "Index Scan", "Parent Relationship": "InitPlan", "Shared Hit Blocks": child},
            {"Node Type": "Index Scan", "Parent Relationship": "Outer", "Shared Hit Blocks": child},
        ]}
        reports.append({"sessions": size, "endpoints": {"submit": {"statement_count": 1, "statements": [
            {"sql_sha256": "probe", "source": "probe:1", "plan": plan},
        ]}}, "failures": [], "expected_failures": []})
    compare_counts(reports[1], reports[0])
    assert reports[1]["invariance_checked"]
    assert not reports[1]["expected_failures"]
    assert reports[1]["failures"] == ([{
        "route": "submit", "kind": "buffer_growth", "source": "probe:1", "sql_sha256": "probe",
        "detail": "Shared blocks grew: 100 -> 300", "shared_blocks": 300,
    }] if failed else [])


def test_modify_table_keeps_total_shared_block_ceiling():
    from scripts.scale_plans import plan_failures
    plan = {"Node Type": "ModifyTable", "Shared Hit Blocks": 1000,
            "Plans": [{"Node Type": "Index Scan", "Shared Hit Blocks": 500}]}
    assert not plan_failures(plan)
    plan["Shared Read Blocks"] = 1
    assert [kind for kind, _ in plan_failures(plan)] == ["buffers"]


@pytest.mark.parametrize("route,sessions,blocks,expected", [
    ("staff_run", 2000, 11000, True),
    ("staff_run", 20000, 11001, False),
    ("staff_sessions", 20000, 11000, True),
    ("staff_cohorts", 2000, 11000, True),
])
def test_staff_buffer_exemption_has_a_per_session_ceiling(route, sessions, blocks, expected):
    from scripts.scale_plans import add_failure, plan_failures, shared_blocks
    plan = {"Node Type": "Index Scan", "Actual Rows": 1,
            "Shared Hit Blocks": blocks // 2, "Shared Read Blocks": blocks - blocks // 2}
    report = {"sessions": sessions, "staff_tenant_sessions": 1000, "failures": [], "expected_failures": []}
    for kind, detail in plan_failures(plan):
        add_failure(report, route, kind, detail, shared_blocks=shared_blocks(plan))
    assert len(report["expected_failures"]) == int(expected)
    assert len(report["failures"]) == int(not expected)
    failure = (report["expected_failures"] + report["failures"])[0]
    assert failure["kind"] == "buffers"
    if expected:
        assert failure["issue"] == "#425"


def test_buffer_exemption_does_not_cover_other_routes():
    from scripts.scale_plans import add_failure, plan_failures
    plan = {"Node Type": "Index Scan", "Actual Rows": 1, "Shared Hit Blocks": 14000}
    report = {"sessions": 2000, "failures": [], "expected_failures": []}
    for kind, detail in plan_failures(plan):
        add_failure(report, "staff_other", kind, detail, shared_blocks=14000)
    assert [failure["kind"] for failure in report["failures"]] == ["buffers"]
    assert not report["expected_failures"]


@pytest.mark.parametrize("blocks,expected,large_hash", [
    (219978, True, "probe"),
    (219979, False, "probe"),
    (219978, True, "changed-bind-count"),
])
def test_staff_buffer_growth_uses_the_larger_runs_session_budget(blocks, expected, large_hash):
    from scripts.scale_plans import compare_counts
    reports = [{"sessions": size, "staff_tenant_sessions": size - 2,
                "endpoints": {"staff_cohorts": {"statement_count": 1, "statements": [
        {"sql_sha256": "probe" if size == 2000 else large_hash,
         "source": "probe:1", "plan": {"Shared Hit Blocks": hits}},
    ]}}, "failures": [], "expected_failures": []} for size, hits in ((2000, 14000), (20000, blocks))]
    compare_counts(reports[1], reports[0])
    assert reports[1]["invariance_checked"]
    assert len(reports[1]["expected_failures"]) == int(expected)
    assert len(reports[1]["failures"]) == int(not expected)
    failure = (reports[1]["expected_failures"] + reports[1]["failures"])[0]
    assert failure["kind"] == "buffer_growth"
    assert failure["shared_blocks"] == blocks
    if expected:
        assert failure["issue"] == "#425"


@pytest.mark.parametrize("large_hash", ["changed-bind-count", "first"])
def test_staff_buffer_source_match_uses_largest_baseline_unless_hash_matches(large_hash):
    from scripts.scale_plans import compare_counts
    route = "staff_run"
    small = {"sessions": 2000, "endpoints": {route: {"statement_count": 3, "statements": [
        {"sql_sha256": key, "source": "probe:1", "plan": {"Shared Hit Blocks": blocks}}
        for key, blocks in (("first", 10000), ("largest", 30000), ("last", 20000))
    ]}}}
    large = {"sessions": 20000, "staff_tenant_sessions": 19998,
             "endpoints": {route: {"statement_count": 3, "statements": [
        {"sql_sha256": large_hash, "source": "probe:1", "plan": {"Shared Hit Blocks": 50000}},
    ]}}, "failures": [], "expected_failures": []}
    compare_counts(large, small)
    assert not large["failures"]
    assert len(large["expected_failures"]) == int(large_hash == "first")
    if large_hash == "first":
        assert large["expected_failures"][0]["detail"] == "Shared blocks grew: 10000 -> 50000"


@pytest.mark.parametrize("route,large_source", [
    ("staff_run", "different:1"), ("staff_other", "probe:1"),
])
def test_buffer_source_match_keeps_missing_sources_and_nonexempt_routes_failing(route, large_source):
    from scripts.scale_plans import compare_counts
    small = {"sessions": 2000, "endpoints": {route: {"statement_count": 1, "statements": [
        {"sql_sha256": "small", "source": "probe:1", "plan": {"Shared Hit Blocks": 14000}},
    ]}}}
    large = {"sessions": 20000, "endpoints": {route: {"statement_count": 1, "statements": [
        {"sql_sha256": "large", "source": large_source, "plan": {"Shared Hit Blocks": 140000}},
    ]}}, "failures": [], "expected_failures": []}
    # The same source on another staff route cannot provide this route's baseline.
    other = {"statement_count": 1, "statements": [
        {"sql_sha256": "other", "source": large_source, "plan": {"Shared Hit Blocks": 14000}},
    ]}
    small["endpoints"]["staff_cohorts"] = other
    large["endpoints"]["staff_cohorts"] = other
    compare_counts(large, small)
    assert not large["expected_failures"]
    assert {failure["sql_sha256"] for failure in large["failures"]} == {"small", "large"}
    assert all(failure["kind"] == "buffer_growth" and failure["detail"] == "Missing matching statement plan"
               for failure in large["failures"])


def test_plan_gate_requires_baseline_before_running_non_2k_lifecycle(tmp_path):
    from scripts.scale_plans import run_gate
    (tmp_path / "seed.json").write_text(json.dumps({"sessions": 20000}))
    with pytest.raises(ValueError, match="baseline"):
        run_gate("postgresql+psycopg://localhost:56433/aiw_scale_test", tmp_path / "participants.json", tmp_path)


@pytest.mark.parametrize("url", [
    "postgresql+psycopg://remote.example:56433/aiw_scale_test",
    "postgresql+psycopg://localhost:5433/aiw_scale_test",
    "postgresql+psycopg://localhost:56433/aiw_scale_test?host=remote.example",
])
def test_plan_gate_rejects_non_disposable_target_before_connecting(url, tmp_path):
    from scripts.scale_plans import run_gate
    with pytest.raises(ValueError, match="disposable"):
        run_gate(url, tmp_path / "participants.json", tmp_path)


@pytest.mark.parametrize("http_mismatch", [False, True])
def test_lifecycle_failure_keeps_measured_route_and_only_safe_http_details(tmp_path, monkeypatch, http_mismatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from scripts import scale_plans, scale_workload

    (tmp_path / "seed.json").write_text(json.dumps({
        "sessions": 2000, "sessions_by_tenant": {"scale-0": 1800, "scale-1": 200},
    }))
    manifest = tmp_path / "participants.json"
    manifest.write_text(json.dumps([{"tenant_id": "scale-1"}]))
    monkeypatch.setenv("AIW_SKIP_STARTUP_PROBE", "true")
    monkeypatch.setattr(scale_workload, "configure", lambda _: None)
    monkeypatch.setattr(scale_workload, "install_provider", lambda: None)
    monkeypatch.setattr(scale_plans, "check_runtime_role", lambda _: None)
    monkeypatch.setattr("sqlalchemy.create_engine", lambda *a, **k: MagicMock())
    response = SimpleNamespace(status_code=503, text="private-response-body")
    client = SimpleNamespace(request=lambda *a, **k: response)
    monkeypatch.setattr("fastapi.testclient.TestClient", lambda _: nullcontext(client))
    monkeypatch.setattr(scale_workload, "enter", lambda *a: {})
    monkeypatch.setattr(scale_workload, "launch", lambda *a: {})

    def prepare(client, row):
        if not http_mismatch:
            raise ValueError("private-exception-text")
        return scale_workload.request(client, "PUT", "/private-path?token=private-token", expected=201)

    monkeypatch.setattr(scale_workload, "prepare", prepare)
    report = scale_plans.run_gate("postgresql+psycopg://localhost:56433/aiw_scale_test", manifest, tmp_path)
    failure = {"route": "preflight", "kind": "lifecycle", "detail": "ValueError"}
    if http_mismatch:
        failure.update(detail="HTTPStatusMismatch", operation="PUT", http_status=503, expected_status=201)
    assert [item for item in report["failures"] if item["kind"] == "lifecycle"] == [failure]
    assert not report["passed"]
    assert report["staff_tenant_sessions"] == 200
    assert "200 seeded sessions in the staff tenant" in (tmp_path / "plans.md").read_text()
    assert "private-" not in (tmp_path / "plans.json").read_text()
    assert "private-" not in (tmp_path / "plans.md").read_text()


def test_plan_security_checks_survive_python_optimize():
    result = subprocess.run([sys.executable, "-O", "-c", '''
from scripts.scale_plans import check_runtime_role, check_cross_tenant
from types import SimpleNamespace
class Connection:
    def __init__(self, values): self.values = iter(values)
    def execute(self, *args):
        value = next(self.values)
        return SimpleNamespace(one=lambda: value, scalar_one=lambda: value)
for values in (((True, False),), ((False, True),), ((False, False), False), ((False, False), True, 1)):
    try: check_runtime_role(Connection(values))
    except RuntimeError: pass
    else: raise RuntimeError("unsafe role or RLS accepted")
try: check_cross_tenant(SimpleNamespace(get=lambda *a, **k: SimpleNamespace(status_code=200)), ["/session"], {})
except RuntimeError: pass
else: raise RuntimeError("cross-tenant leak accepted")
'''], env={**os.environ, "PYTHONPATH": "apps/api"}, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.fixture(scope="module")
def scale_report():
    if not os.environ.get("AIW_SCALE_DB_URL"):
        pytest.skip("Set AIW_SCALE_DB_URL for the database scale gate")
    # A fresh process gives every imported repository the runtime-role engine;
    # normal conftest intentionally uses an owner-role, disposable tiny database.
    result = subprocess.run(
        [sys.executable, "apps/api/scripts/scale_plans.py"],
        cwd=Path(__file__).resolve().parents[3], capture_output=True, text=True,
    )
    report = Path(os.environ["AIW_SCALE_OUTPUT"]) / "plans.json"
    assert report.exists(), result.stdout + result.stderr
    payload = json.loads(report.read_text())
    assert result.returncode == (0 if payload["passed"] else 1), result.stdout + result.stderr
    return payload


def test_participant_hot_paths_at_scale(scale_report):
    assert scale_report["passed"], scale_report["failures"]


@pytest.mark.parametrize("read", [
    "study_entry", "unique_event", "preflight", "save_timebox", "first_feedback",
    "task_two", "chat_closed", "chat_served", "chat_opened", "participant_identity",
])
def test_participant_read_plan_and_result_regression(scale_report, read):
    checks = scale_report["participant_reads"][read]
    assert checks["samples"] > 0
    assert checks["positive"], "The cross-tenant negative needs a visible same-tenant row"
    assert checks["response_equal"]
    assert checks["cross_tenant_denied"]
    assert not checks["plan_failures"]
    if baseline := os.environ.get("AIW_SCALE_BASELINE"):
        small = json.loads(Path(baseline).read_text())["participant_reads"][read]
        # Same 2x rule as buffer growth: heap work must stay bounded with the 10x seed.
        for mode in ("custom", "generic"):
            assert checks["peak_node_work"][mode] <= 2 * small["peak_node_work"][mode]


@pytest.mark.parametrize("trigger", [None, "scan", "sleep"])
def test_gate_checks_generic_reads_and_after_trigger_work(tmp_path, monkeypatch, trigger):
    from sqlalchemy import text
    from app.db.session import engine
    from scripts import scale_plans, scale_workload, seed_scale

    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE scale_plan_probe (id int PRIMARY KEY, value text)"))
        conn.execute(text("INSERT INTO scale_plan_probe SELECT n, CASE WHEN n=1 THEN 'rare' ELSE 'common' END "
                          "FROM generate_series(1, 2000) n"))
        conn.execute(text("CREATE INDEX ON scale_plan_probe (value) WHERE value='rare'"))
        conn.execute(text("ANALYZE scale_plan_probe"))
        conn.execute(text("CREATE TABLE scale_trigger_probe AS SELECT n FROM generate_series(1, 20000) n"))
        body = "PERFORM * FROM scale_trigger_probe" if trigger == "scan" else "PERFORM pg_sleep(0.06)"
        conn.execute(text("CREATE FUNCTION scale_slow_trigger() RETURNS trigger LANGUAGE plpgsql AS "
                          f"$$ BEGIN {body}; RETURN NEW; END $$"))
        conn.execute(text("CREATE TRIGGER slow AFTER UPDATE ON scale_plan_probe "
                          "FOR EACH ROW EXECUTE FUNCTION scale_slow_trigger()"))
    (tmp_path / "seed.json").write_text(json.dumps({"sessions": 2000, "sessions_by_tenant": {"scale-0": 2000}}))
    manifest = tmp_path / "participants.json"
    manifest.write_text('[{"tenant_id": "scale-0"}]')
    monkeypatch.setattr(seed_scale, "validate_target", lambda _: None)
    monkeypatch.setattr(scale_workload, "configure", lambda _: None)
    monkeypatch.setattr(scale_workload, "install_provider", lambda: None)
    monkeypatch.setattr(scale_plans, "check_runtime_role", lambda _: None)
    monkeypatch.setenv("AIW_SKIP_STARTUP_PROBE", "true")

    def enter(*args):
        with engine.begin() as conn:
            if trigger:
                conn.execute(text("UPDATE scale_plan_probe SET value='changed' WHERE id=1"))
            else:
                conn.execute(text("SELECT * FROM scale_plan_probe WHERE value=:value"), {"value": "rare"}).all()
        raise ValueError("End the probe before the remaining lifecycle")

    monkeypatch.setattr(scale_workload, "enter", enter)
    try:
        report = scale_plans.run_gate(engine.url, manifest, tmp_path)
        statements = report["endpoints"]["entry"]["statements"]
        failures = [f for f in report["failures"] if f["route"] == "entry" and f["kind"] != "lifecycle"]
        if trigger:
            assert len(statements) == 1
            if trigger == "scan":
                assert statements[0]["table_work"]["scale_trigger_probe"] == {
                    "seq_scan": 1, "seq_tup_read": 20000, "idx_tup_fetch": 0,
                }
                assert any(f["kind"] == "seq_scan" and "scale_trigger_probe" in f["detail"] for f in failures)
            else:
                assert statements[0]["trigger_ms"] >= 60
                assert not failures
        else:
            assert {s["plan_mode"] for s in statements} == {"custom", "generic"}
            assert all(f["plan_mode"] == "generic" for f in failures)
            assert {f["kind"] for f in failures} >= {"rows", "seq_scan"}
            assert "rare" not in (tmp_path / "plans.json").read_text()
    finally:
        with engine.begin() as conn:
            conn.execute(text("DROP TABLE scale_plan_probe"))
            conn.execute(text("DROP TABLE scale_trigger_probe"))
            conn.execute(text("DROP FUNCTION scale_slow_trigger()"))


@pytest.mark.parametrize("parameters,sql", [
    ({"value": "private'value", "unused": 7}, "SELECT %(value)s::text WHERE %(value)s::text LIKE 'private%%'"),
    (("private'value",), "SELECT %s::text"),
    ({"value": None}, "SELECT %(value)s::text"),
    ({}, "SELECT '100%%'::text"),
])
def test_generic_replay_binds_parameters_and_cleans_up(parameters, sql):
    from sqlalchemy import text
    from app.db.session import engine
    from scripts.scale_plans import explain_statement

    item = {"sql": sql, "parameters": parameters, "settings": {"app.extra_scope": "probe"}}
    for _ in range(2):
        plan = explain_statement(engine, item, generic=True)
        assert plan["Plan"]["Actual Rows"] == 1
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM pg_prepared_statements WHERE name='scale_gate_read'")).scalar_one() == 0
        assert conn.execute(text("SELECT current_setting('plan_cache_mode')")).scalar_one() == "auto"


@pytest.mark.parametrize("divisor", [1, 0])
def test_generic_replay_cleans_up_after_rollback_deallocates_all(divisor):
    import psycopg
    from sqlalchemy import create_engine, text
    from app.db.session import engine
    from scripts.scale_plans import explain_statement

    # One pooled connection keeps psycopg's auto-prepare counts across checkouts.
    # Its rollback then sends DEALLOCATE ALL, which also drops scale_gate_read.
    single = create_engine(engine.url, pool_size=1, max_overflow=0)
    try:
        with single.begin() as conn:
            for _ in range(6):
                conn.execute(text("SELECT 1"))
            assert conn.execute(text("SELECT count(*) FROM pg_prepared_statements")).scalar_one() > 0
        item = {"sql": "SELECT 1 / %(value)s::int", "parameters": {"value": divisor}, "settings": {}}
        if divisor:
            assert explain_statement(single, item, generic=True)["Plan"]["Actual Rows"] == 1
        else:
            with pytest.raises(psycopg.errors.DivisionByZero):
                explain_statement(single, item, generic=True)
        with single.connect() as conn:
            assert conn.execute(text("SELECT count(*) FROM pg_prepared_statements WHERE name='scale_gate_read'")).scalar_one() == 0
    finally:
        single.dispose()


@pytest.mark.parametrize("missing", [False, True])
def test_buffer_growth_does_not_hide_generic_work_behind_custom_plan(missing):
    from scripts.scale_plans import compare_counts
    reports = []
    for size, generic_blocks in ((2000, 3), (20000, 30)):
        statements = [{"sql_sha256": "same", "source": "probe:1", "plan_mode": mode,
                       "plan": {"Shared Hit Blocks": blocks}}
                      for mode, blocks in (("custom", 100), ("generic", generic_blocks))
                      if not (missing and size == 2000 and mode == "generic")]
        reports.append({"sessions": size, "endpoints": {"progress": {"statement_count": 1, "statements": statements}},
                        "failures": [], "expected_failures": []})
    compare_counts(reports[1], reports[0])
    failure, = reports[1]["failures"]
    assert failure["kind"] == "buffer_growth"
    assert failure["plan_mode"] == "generic"
    assert failure["detail"] == ("Missing matching statement plan" if missing else "Shared blocks grew: 3 -> 30")


def test_participant_work_growth_compares_each_plan_mode():
    from scripts.scale_plans import compare_counts
    reports = [{"sessions": size, "endpoints": {}, "failures": [], "expected_failures": [],
                "participant_reads": {"preflight": {"peak_node_work": {"custom": 100, "generic": work}}}}
               for size, work in ((2000, 1), (20000, 10))]
    compare_counts(reports[1], reports[0])
    failure, = reports[1]["failures"]
    assert failure["kind"] == "node_work_growth"
    assert failure["plan_mode"] == "generic"


def test_write_table_work_growth_includes_triggers_and_skips_bounded_relations():
    from scripts.scale_plans import compare_counts
    metric = "idx_tup_fetch"
    reports = []
    for size, work in ((2000, 1), (20000, 10)):
        statement = {"sql_sha256": "write", "source": "probe:1", "plan_mode": "custom",
                     "plan": {"Node Type": "ModifyTable"},
                     "table_work": {table: {metric: work} for table in ("job_runs", "job_dispatch_summary")}}
        reports.append({"sessions": size, "endpoints": {"submit": {"statement_count": 1, "statements": [statement]}},
                        "failures": [], "expected_failures": []})
    compare_counts(reports[1], reports[0])
    failure, = reports[1]["failures"]
    assert failure["kind"] == "table_work_growth"
    assert "job_runs" in failure["detail"] and metric in failure["detail"]
