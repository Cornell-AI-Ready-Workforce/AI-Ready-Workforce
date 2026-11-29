"""Live RLS state at Alembic head for every TENANT_OWNED table.

``tests/test_tenant_coverage_gate.py`` only parses migration source. This test
reads the migrated catalog instead: each TENANT_OWNED table must have RLS
enabled and forced, and each DML command must be covered by a permissive
policy scoped to ``app.current_tenant_id``. Permissive policies combine with
``OR``, so every permissive policy must be the exact tenant predicate or an
exact entry in ``_ALLOWED_POLICIES``; any other predicate fails.
"""

from __future__ import annotations

from typing import NamedTuple

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.startup_probe import _tenant_owned_table_names


pytestmark = [pytest.mark.tenancy, pytest.mark.postgres]

_COMMANDS = ("SELECT", "INSERT", "UPDATE", "DELETE")
# Append-only tables: UPDATE/DELETE have no policy, so forced RLS denies them.
_APPEND_ONLY = {
    "event_logs": {"UPDATE", "DELETE"},
    "scenario_revisions": {"UPDATE", "DELETE"},
}
# The tenant predicate as pg_policies deparses it for a varchar ``tenant_id``.
_TENANT = "((tenant_id)::text = NULLIF(current_setting('app.current_tenant_id'::text, true), ''::text))"
_OPERATOR_IN_TENANT = (
    f"({_TENANT} AND (current_setting('app.actor_type'::text, true) = "
    "ANY (ARRAY['operator'::text, 'platform_operator'::text])))"
)
_RUBRIC_ACCESS = (
    "((NULLIF(current_setting('app.current_tenant_id'::text, true), ''::text) IS NOT NULL) AND "
    "((owner_tenant_id IS NULL) OR ((owner_tenant_id)::text = "
    "NULLIF(current_setting('app.current_tenant_id'::text, true), ''::text))))"
)
_RUBRIC_OWNED = "((owner_tenant_id)::text = NULLIF(current_setting('app.current_tenant_id'::text, true), ''::text))"


class Policy(NamedTuple):
    policyname: str
    permissive: str
    roles: tuple[str, ...]
    cmd: str
    qual: str | None
    with_check: str | None


# Reviewed permissive policies that are not the plain tenant predicate, keyed by
# (table, policy name), with whether the policy scopes rows to the tenant. Each
# must match the live row exactly; a new entry needs owner review. The launch
# token and Resend lookups are in architecture/identity-and-tenancy.md.
_ALLOWED_POLICIES: dict[tuple[str, str], tuple[Policy, bool]] = {
    ("assessment_participants", "assessment_participant_launch_token_select"): (
        Policy(
            "assessment_participant_launch_token_select",
            "PERMISSIVE",
            ("public",),
            "SELECT",
            "((launch_token_hash)::text = "
            "NULLIF(current_setting('app.assessment_launch_token_hash'::text, true), ''::text))",
            None,
        ),
        False,
    ),
    ("email_deliveries", "email_deliveries_provider_message_select"): (
        Policy(
            "email_deliveries_provider_message_select",
            "PERMISSIVE",
            ("public",),
            "SELECT",
            "((provider_message_id)::text = "
            "NULLIF(current_setting('app.resend_provider_message_id'::text, true), ''::text))",
            None,
        ),
        False,
    ),
    ("scenario_revisions", "operator_read"): (
        Policy("operator_read", "PERMISSIVE", ("public",), "SELECT", _OPERATOR_IN_TENANT, None),
        True,
    ),
    ("scenario_revisions", "operator_append"): (
        Policy("operator_append", "PERMISSIVE", ("public",), "INSERT", None, _OPERATOR_IN_TENANT),
        True,
    ),
    # Unauthenticated lookup keyed by a digest, the same shape as the launch-token
    # and Resend lookups (apps/api/app/services/staff_auth.py).
    ("staff_setup_tokens", "setup_digest_select"): (
        Policy(
            "setup_digest_select",
            "PERMISSIVE",
            ("public",),
            "SELECT",
            "((token_hash)::text = NULLIF(current_setting('app.staff_setup_digest'::text, true), ''::text))",
            None,
        ),
        False,
    ),
    # Global rubrics have owner_tenant_id NULL and every tenant may read them.
    # Writes require the owning tenant (20261110_0001_rubric_writes).
    ("rubrics", "rubric_tenant_select"): (
        Policy("rubric_tenant_select", "PERMISSIVE", ("public",), "SELECT", _RUBRIC_ACCESS, None),
        True,
    ),
    ("rubrics", "rubric_tenant_insert"): (
        Policy("rubric_tenant_insert", "PERMISSIVE", ("public",), "INSERT", None, _RUBRIC_OWNED),
        True,
    ),
    ("rubrics", "rubric_tenant_update"): (
        Policy("rubric_tenant_update", "PERMISSIVE", ("public",), "UPDATE", _RUBRIC_OWNED, _RUBRIC_OWNED),
        True,
    ),
    ("rubrics", "rubric_tenant_delete"): (
        Policy("rubric_tenant_delete", "PERMISSIVE", ("public",), "DELETE", _RUBRIC_OWNED, None),
        True,
    ),
}


def _is_tenant_policy(p: Policy) -> bool:
    using = None if p.cmd == "INSERT" else _TENANT
    check = _TENANT if p.cmd in ("INSERT", "UPDATE", "ALL") else None
    return p.roles == ("public",) and p.cmd in (*_COMMANDS, "ALL") and (p.qual, p.with_check) == (using, check)


def _policy_problems(table: str, policies: list[Policy]) -> list[str]:
    problems: list[str] = []
    scoped: list[Policy] = []
    for p in policies:
        # A restrictive policy is combined with AND, so it can only narrow access.
        if p.permissive != "PERMISSIVE":
            continue
        allowed = _ALLOWED_POLICIES.get((table, p.policyname))
        if allowed is not None:
            if p != allowed[0]:
                problems.append(f"{p.policyname}: allowlisted policy changed")
            elif allowed[1]:
                scoped.append(p)
        elif _is_tenant_policy(p):
            scoped.append(p)
        else:
            problems.append(f"{p.policyname}: permissive policy is not the tenant predicate")
    for cmd in _COMMANDS:
        if cmd in _APPEND_ONLY.get(table, set()):
            if any(p.cmd in (cmd, "ALL") for p in policies):
                problems.append(f"{cmd}: append-only table has a policy")
            continue
        if not any(p.cmd in (cmd, "ALL") for p in scoped):
            problems.append(f"{cmd}: no tenant-scoped permissive policy")
    return problems


def test_every_tenant_owned_table_has_forced_rls_and_tenant_policies_at_head(
    owner_engine: Engine,
) -> None:
    tables = sorted(set(_tenant_owned_table_names()))
    assert tables
    failures: dict[str, list[str]] = {}
    with owner_engine.connect() as conn:
        for table in tables:
            problems: list[str] = []
            row = conn.execute(
                text(
                    "SELECT c.relrowsecurity, c.relforcerowsecurity FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = 'public' AND c.relname = :t"
                ),
                {"t": table},
            ).one_or_none()
            if row is None:
                failures[table] = ["table missing at head"]
                continue
            if not row.relrowsecurity:
                problems.append("relrowsecurity=false")
            if not row.relforcerowsecurity:
                problems.append("relforcerowsecurity=false")
            rows = conn.execute(
                text(
                    "SELECT policyname, permissive, roles, cmd, qual, with_check "
                    "FROM pg_policies WHERE schemaname = 'public' AND tablename = :t"
                ),
                {"t": table},
            ).all()
            policies = [Policy(r.policyname, r.permissive, tuple(r.roles), r.cmd, r.qual, r.with_check) for r in rows]
            problems.extend(_policy_problems(table, policies))
            if problems:
                failures[table] = problems
    assert not failures, f"Tables failing live RLS state at head: {failures}"
