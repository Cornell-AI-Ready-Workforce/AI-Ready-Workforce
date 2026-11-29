"""Decision rules of the live RLS head test, on synthetic ``pg_policies`` rows."""

from __future__ import annotations

from tests_tenancy_postgres.test_live_rls_state_at_head import Policy, _policy_problems


TENANT = "((tenant_id)::text = NULLIF(current_setting('app.current_tenant_id'::text, true), ''::text))"
LAUNCH_TOKEN = (
    "((launch_token_hash)::text = NULLIF(current_setting('app.assessment_launch_token_hash'::text, true), ''::text))"
)


def _tenant_policies() -> list[Policy]:
    return [
        Policy("tenant_select", "PERMISSIVE", ("public",), "SELECT", TENANT, None),
        Policy("tenant_insert", "PERMISSIVE", ("public",), "INSERT", None, TENANT),
        Policy("tenant_update", "PERMISSIVE", ("public",), "UPDATE", TENANT, TENANT),
        Policy("tenant_delete", "PERMISSIVE", ("public",), "DELETE", TENANT, None),
    ]


def test_tenant_policies_pass() -> None:
    assert _policy_problems("admin_policies", _tenant_policies()) == []


def test_tenant_predicate_widened_with_or_true_fails() -> None:
    widened = Policy("tenant_wide", "PERMISSIVE", ("public",), "SELECT", f"({TENANT} OR true)", None)
    assert _policy_problems("admin_policies", [*_tenant_policies(), widened]) == [
        "tenant_wide: permissive policy is not the tenant predicate"
    ]


def test_with_check_widened_with_or_true_fails() -> None:
    widened = Policy("tenant_wide", "PERMISSIVE", ("public",), "UPDATE", TENANT, f"({TENANT} OR true)")
    assert _policy_problems("admin_policies", [*_tenant_policies(), widened]) == [
        "tenant_wide: permissive policy is not the tenant predicate"
    ]


def test_non_tenant_permissive_policy_fails() -> None:
    extra = Policy("by_token", "PERMISSIVE", ("public",), "SELECT", LAUNCH_TOKEN, None)
    assert _policy_problems("admin_policies", [*_tenant_policies(), extra]) == [
        "by_token: permissive policy is not the tenant predicate"
    ]


def test_tenant_predicate_for_another_role_fails() -> None:
    other_role = Policy("tenant_app", "PERMISSIVE", ("aiw_app",), "ALL", TENANT, TENANT)
    assert _policy_problems("admin_policies", [*_tenant_policies(), other_role]) == [
        "tenant_app: permissive policy is not the tenant predicate"
    ]


def test_allowlisted_policy_passes() -> None:
    allowed = Policy(
        "assessment_participant_launch_token_select", "PERMISSIVE", ("public",), "SELECT", LAUNCH_TOKEN, None
    )
    assert _policy_problems("assessment_participants", [*_tenant_policies(), allowed]) == []


def test_allowlisted_policy_with_changed_predicate_fails() -> None:
    changed = Policy(
        "assessment_participant_launch_token_select",
        "PERMISSIVE",
        ("public",),
        "SELECT",
        f"({LAUNCH_TOKEN} OR true)",
        None,
    )
    assert _policy_problems("assessment_participants", [*_tenant_policies(), changed]) == [
        "assessment_participant_launch_token_select: allowlisted policy changed"
    ]


def test_insert_without_with_check_fails() -> None:
    policies = [p for p in _tenant_policies() if p.cmd != "INSERT"]
    policies.append(Policy("tenant_insert", "PERMISSIVE", ("public",), "INSERT", None, None))
    assert _policy_problems("admin_policies", policies) == [
        "tenant_insert: permissive policy is not the tenant predicate",
        "INSERT: no tenant-scoped permissive policy",
    ]
