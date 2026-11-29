from __future__ import annotations

from app.services.tenant_cleanup_plan import (
    CONTRACT_VERSION,
    build_tenant_cleanup_plan,
    render_cleanup_sql,
)


def _order_index(plan: dict, table_name: str) -> int:
    return plan["deletion_order"].index(table_name)


def test_cleanup_plan_is_non_destructive_and_tenant_scoped() -> None:
    plan = build_tenant_cleanup_plan()

    assert plan["contract"] == CONTRACT_VERSION
    assert plan["execution_mode"] == "non_destructive_plan_only"
    assert plan["tenant_scope_parameter"] == "tenant_id"
    assert plan["table_count"] == len(plan["deletion_order"])
    assert "organizations" not in plan["deletion_order"]
    assert "analytics_score_completions" not in plan["deletion_order"]
    assert "organizations" in plan["excluded_table_kinds"]["global_shared"]
    assert "rubrics" in plan["deletion_order"]
    assert "tenant_owned" not in plan["excluded_table_kinds"]

    for table in plan["tables"]:
        owner_column = "owner_tenant_id" if table["table_name"] == "rubrics" else "tenant_id"
        assert table["delete_sql"] == (
            f"DELETE FROM {table['table_name']} WHERE {owner_column} = :tenant_id;"
        )


def test_cleanup_plan_orders_children_before_parent_tables() -> None:
    plan = build_tenant_cleanup_plan()

    for child in (
        "event_logs",
        "score_results",
        "score_runs",
        "reports",
        "human_reviews",
        "assistant_feedback",
        "interpretation_views",
        "context_injection_traces",
        "session_memory_digests",
        "deliverables",
        "oral_responses",
        "workspace_dictation_recordings",
    ):
        assert _order_index(plan, child) < _order_index(plan, "sessions")

    assert _order_index(plan, "job_attempts") < _order_index(plan, "job_runs")
    assert _order_index(plan, "memory_chunks") < _order_index(plan, "memory_entries")
    assert _order_index(plan, "calibration_scores") < _order_index(plan, "calibration_cohorts")
    assert _order_index(plan, "calibration_scores") < _order_index(plan, "submission_reviews")
    assert _order_index(plan, "case_datasets") < _order_index(plan, "case_specs")
    assert _order_index(plan, "sessions") < _order_index(plan, "task_families")


def test_cleanup_sql_renders_rollback_default_script() -> None:
    sql = render_cleanup_sql(build_tenant_cleanup_plan())

    assert "BEGIN;" in sql
    assert "SET LOCAL app.current_tenant_id = :'tenant_id';" in sql
    assert "DELETE FROM sessions WHERE tenant_id = :'tenant_id';" in sql
    assert "DELETE FROM rubrics WHERE owner_tenant_id = :'tenant_id';" in sql
    assert sql.rstrip().endswith("ROLLBACK;")
    assert "COMMIT;" not in sql
