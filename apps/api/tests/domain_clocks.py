from app.schemas import (
    assessments,
    audit as schema_audit,
    cases,
    contracts,
    email,
    identity,
    intake,
    jobs,
    memory,
    operator,
    retention,
    sessions,
    source_packs,
    task_families,
    tenancy,
    workspace,
)
from app.repositories import sql_store
from app.repositories.sql_store_domains import (
    audit,
    events,
    idempotency,
    maps,
    workspace_changesets,
    workspace_context,
    workspace_operations,
    workspace_revisions,
    workspace_shell,
    workspace_tools,
)


def freeze_clocks(monkeypatch, fixture_datetime, now):
    for module in (
        assessments,
        schema_audit,
        cases,
        contracts,
        email,
        identity,
        intake,
        jobs,
        memory,
        operator,
        retention,
        sessions,
        source_packs,
        task_families,
        tenancy,
        workspace,
    ):
        monkeypatch.setattr(module, "datetime", fixture_datetime)
    for module in (
        sql_store,
        audit,
        events,
        idempotency,
        maps,
        workspace_changesets,
        workspace_context,
        workspace_operations,
        workspace_revisions,
        workspace_shell,
        workspace_tools,
    ):
        monkeypatch.setattr(module, "_now", lambda: now)
