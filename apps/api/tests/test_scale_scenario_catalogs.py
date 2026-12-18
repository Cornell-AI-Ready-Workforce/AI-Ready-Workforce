"""The two fixed scenario catalogs may stay small. Session history must never inherit that rule."""

import pytest

from scripts import scale_plans as gate


def report(sessions, **rows):
    return dict(sessions=sessions, endpoints={}, failures=[], expected_failures=[], scenario_catalog_rows=rows)


@pytest.mark.parametrize("table", ["scenario_copies", "scenario_assignments"])
def test_small_scenario_catalog_reads_keep_the_same_row_and_buffer_checks(table):
    plan = {"Node Type": "Seq Scan", "Relation Name": table, "Actual Rows": 1, "Rows Removed by Filter": 1}
    assert ("seq_scan", f"Sequential scan on {table}") in gate.plan_failures(plan)
    assert not gate.plan_failures(plan, {table: 2})
    for n in [0, 1, 3]:
        assert gate.plan_failures(plan, {table: n})
    assert gate.plan_failures({**plan, "Relation Name": "sessions"}, {"sessions": 2})
    assert gate.plan_failures({"Node Type": "ModifyTable", "Plans": [plan]}, {table: 2})
    many = {**plan, "Actual Loops": 251}
    assert gate.plan_failures(many, {table: 2})
    assert gate.peak_node_work(many) == 251
    assert gate.plan_failures({**plan, "Shared Hit Blocks": 1001}, {table: 2})
    assert table not in gate.BOUNDED_SCANS


def test_an_older_baseline_needs_fresh_counts():
    baseline = report(2000)
    del baseline["scenario_catalog_rows"]
    current = report(20000, scenario_assignments=2, scenario_copies=0)
    gate.compare_counts(current, baseline)
    failure, = current["failures"]
    assert failure["kind"] == "invariance" and "regenerate" in failure["detail"]


def test_scenario_catalog_counts_must_be_fixed_across_both_sizes():
    baseline = report(2000, scenario_assignments=2, scenario_copies=0)
    for count in (0, 1, 2, 20):
        current = report(20000, scenario_assignments=2, scenario_copies=count)
        gate.compare_counts(current, baseline)
        assert [r["kind"] for r in current["failures"]] == (["invariance"] if count else [])
