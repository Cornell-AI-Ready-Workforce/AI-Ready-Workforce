"""Passing tenancy evidence is reusable only for unchanged inputs."""
import json

from test_prepush import checkout as checkout, events, invoke


def test_passing_tenancy_evidence_reuses_only_unchanged_inputs(checkout):
    relevant = "apps/api/app/repositories/sql_store.py"
    assert invoke(checkout, PROBE_DIFF=relevant).returncode == 0
    evidence = checkout[0] / "output/prepush/tenancy-pass.json"
    assert json.loads(evidence.read_text()) == {"revision": "b" * 40}
    second = invoke(checkout, PROBE_DIFF=relevant, PROBE_SINCE_PASS="apps/app/components/label.tsx")
    assert second.returncode == 0, second.stdout + second.stderr
    assert "reuse passing tenancy evidence" in second.stdout
    assert sum(row["command"] == "make tenancy-postgres-test" and row["event"] == "start"
               for row in events(checkout)) == 1
    third = invoke(checkout, PROBE_DIFF=relevant, PROBE_SINCE_PASS=relevant)
    assert third.returncode == 0, third.stdout + third.stderr
    assert sum(row["command"] == "make tenancy-postgres-test" and row["event"] == "start"
               for row in events(checkout)) == 2


def test_force_tenancy_ignores_passing_evidence(checkout):
    assert invoke(checkout, PROBE_DIFF="uv.lock").returncode == 0
    result = invoke(checkout, PROBE_DIFF="uv.lock", PREPUSH_TENANCY="1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert sum(row["command"] == "make tenancy-postgres-test" and row["event"] == "start"
               for row in events(checkout)) == 2


def test_failed_forced_run_invalidates_previous_pass(checkout):
    assert invoke(checkout, PROBE_DIFF="uv.lock").returncode == 0
    failed = invoke(checkout, PROBE_DIFF="uv.lock", PREPUSH_TENANCY="1",
                    PROBE_FAIL="make tenancy-postgres-test")
    assert failed.returncode != 0
    assert not (checkout[0] / "output/prepush/tenancy-pass.json").exists()
    assert invoke(checkout, PROBE_DIFF="uv.lock").returncode == 0
    assert sum(row["command"] == "make tenancy-postgres-test" and row["event"] == "start"
               for row in events(checkout)) == 3


def test_invalid_tenancy_evidence_runs_full_suite(checkout):
    evidence = checkout[0] / "output/prepush/tenancy-pass.json"
    evidence.parent.mkdir(parents=True)
    evidence.write_text('{"revision":"not-a-commit"}')
    result = invoke(checkout, PROBE_DIFF="uv.lock")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Tenancy evidence unavailable" in result.stdout
    assert any(row["command"] == "make tenancy-postgres-test" for row in events(checkout))
