"""Copy synthetic lifecycle history while keeping catalogs fixed."""

from datetime import datetime, timedelta
import hashlib
import json
import re
from uuid import UUID

from sqlalchemy import JSON, UniqueConstraint, select

# Tenant/catalog/auth state is shared by the participant histories, never amplified.
CATALOG_TABLES = {
    "organizations", "tenant_configs", "tenant_public_profiles", "users", "memberships", "job_dispatch_summary",
    "case_specs", "task_families", "rubrics", "source_packs", "assessment_runs",
    "scenario_assignments", "business_context_packs", "admin_policies", "tenant_databases",
    "synthetic_staff_access", "org_invites", "staff_setup_tokens", "sso_state", "employee_upload_batches",
    "employee_links", "email_deliveries", "email_delivery_events", "scenario_revisions", "scenario_copies",
    "task_quality_signals", "generator_idempotency_ledger", "generator_conversations", "release_gate_snapshots",
    "calibration_cohorts",
}

# Explicit coverage makes a new tenant table require an audit before it can enter COPY.
HISTORY_TABLES = {
    "analytics_ai_call_summaries", "analytics_delivery_events", "analytics_review_overrides",
    "analytics_score_completions", "analytics_session_submissions", "audit_logs", "fairness_smoke_runs",
    "idempotency_cache", "job_runs", "memory_entries", "redteam_runs", "case_datasets", "job_attempts",
    "memory_chunks", "sessions", "appeal_requests", "assessment_participants", "assistant_feedback",
    "calibration_adjudications", "candidate_workspace_artifacts", "candidate_workspace_change_sets",
    "candidate_workspace_messages", "candidate_workspace_staged_outputs", "candidate_workspace_tool_invocations",
    "context_injection_traces", "deliverables", "employer_session_views", "event_logs", "evidence_packets",
    "export_runs", "feedback_chat_messages", "human_reviews", "interpretation_views", "oral_responses",
    "reports", "review_queue", "score_runs", "session_classified_actions", "session_memory_digests",
    "session_segments", "submission_reviews", "workspace_dictation_recordings", "calibration_scores",
    "candidate_workspace_artifact_revisions", "candidate_workspace_context_items", "llm_call_records",
    "score_promotions", "score_results", "steps_judge_checkpoints",
}

UUID_PATTERN = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")


def cohort_id(tenant, person):
    # Same join key as analytics_outbox.cohort_id_for, without importing a configured DB engine.
    return hashlib.sha256(f"{tenant}\x1f{person}".encode()).hexdigest()


def snapshot_templates(engine, tables, tenant):
    """Read all history of one template pair, omitting PostgreSQL generated columns."""
    templates, catalog_ids = {}, set()
    with engine.connect() as conn:
        session_table = next(table for table in tables if table.name == "sessions")
        sessions = conn.execute(select(session_table).where(session_table.c.tenant_id == tenant)).mappings().all()
        people = {str(row[key]) for row in sessions for key in ("id", "candidate_id")}
        cohorts = [cohort_id(tenant, person) for person in people]
        for table in tables:
            if table.name in CATALOG_TABLES:
                for row in conn.execute(select(table)).mappings():
                    catalog_ids.update(UUID_PATTERN.findall(json.dumps(dict(row), default=str)))
                    catalog_ids.update(value for value in row.values() if isinstance(value, str))
                continue
            columns = [column for column in table.c if column.computed is None]
            if "tenant_id" in table.c:
                query = select(*columns).where(table.c.tenant_id == tenant)
            elif table.name == "idempotency_cache":
                query = select(*columns).where(table.c.scope.startswith(tenant + ":"), table.c.scope != tenant + ":generate")
            elif "cohort_id" in table.c:
                query = select(*columns).where(table.c.cohort_id.in_(cohorts))
            elif table.name == "analytics_delivery_events":
                query = select(*columns).where(table.c.payload["cohort_id"].as_string().in_(cohorts))
            else:
                continue
            if table.name not in HISTORY_TABLES:
                raise ValueError(f"scale_clone_table_unclassified:{table.name}")
            rows = [dict(row) for row in conn.execute(query).mappings()]
            if rows:
                templates[table.name] = rows
    return templates, catalog_ids


def identity_inputs(templates, tables, catalog_ids):
    candidates = set(UUID_PATTERN.findall(json.dumps(templates, default=str))) - catalog_ids
    # Catalog diagnostics may name a generation job; growing primary keys must still change.
    for table in tables:
        unique = [item.columns for item in table.constraints if isinstance(item, UniqueConstraint)]
        unique += [index.columns for index in table.indexes if index.unique]
        for original in templates.get(table.name, []):
            for columns in unique:
                for column in columns:
                    value = original.get(column.name)
                    if (column.name != "tenant_id" and column.name.endswith("_id")
                            and isinstance(value, str) and value not in catalog_ids):
                        candidates.add(value)
            for column in table.primary_key.columns:
                candidates.update(UUID_PATTERN.findall(str(original[column.name])))
                if column.name != "tenant_id" and (column.name == "id" or column.name.endswith("_id")):
                    candidates.add(str(original[column.name]))
    subjects = sorted({row["candidate_id"] for row in templates["sessions"]})
    people = {str(row[key]) for row in templates["sessions"] for key in ("id", "candidate_id")}
    return sorted(candidates), subjects, sorted(people)


def clone_ids(inputs, *, tenant, number, rng):
    candidates, subjects, people = inputs
    ids = {old: str(UUID(int=rng.getrandbits(128), version=4)) for old in candidates}
    for index, subject in enumerate(subjects):
        ids[subject] = f"scale-candidate-{tenant}-{number}-{index}"
    for person in people:
        ids[cohort_id(tenant, person)] = cohort_id(tenant, ids[person])
    return ids


def remap(value, ids):
    if isinstance(value, str):
        return ids.get(value, UUID_PATTERN.sub(lambda match: ids.get(match[0], match[0]), value))
    if isinstance(value, dict):
        return {key: remap(item, ids) for key, item in value.items()}
    if isinstance(value, list):
        return [remap(item, ids) for item in value]
    return value


def clone_rows(templates, ids, *, age):
    batch = {}
    salt = hashlib.sha256(json.dumps(sorted(ids.items())).encode()).hexdigest()
    for name, rows in templates.items():
        batch[name] = []
        for original in rows:
            copied = remap(original, ids)
            if name == "sessions" and copied.get("feedback_instance_content"):
                # The served event points to a UUID key, not just a value in the JSON.
                copied["feedback_instance_content"] = {
                    ids[instance_id]: content
                    for instance_id, content in copied["feedback_instance_content"].items()
                }
            for column, value in copied.items():
                if isinstance(value, datetime) and column in {"created_at", "updated_at", "recorded_at"}:
                    copied[column] = value - age
            if name == "job_runs":
                if copied["status"] not in {"completed", "failed_permanent"}:
                    raise ValueError("scale_clone_nonterminal_job")
                # Preserve remapped product join keys; namespace only fixed request identities.
                if original["idempotency_key"] is not None and copied["idempotency_key"] == original["idempotency_key"]:
                    identity = json.dumps([original["idempotency_scope"], original["idempotency_key"], copied["id"]])
                    copied["idempotency_key"] = "scale-history-" + hashlib.sha256(identity.encode()).hexdigest()
                copied.update(lease_owner=None, lease_expires_at=None)
            if name == "idempotency_cache":
                copied["key"] = hashlib.sha256(f"{salt}:{original['scope']}:{original['key']}".encode()).hexdigest()
            if name == "assessment_participants":
                copied["launch_token_hash"] = hashlib.sha256(f"scale-launch:{copied['id']}".encode()).hexdigest()
                copied["participant_email"] = f"{copied['id']}@example.test"
                external = copied["launch_metadata"].get("external_ref")
                if external is not None:
                    external["participant_id"] = hashlib.sha256(f"{salt}:{external['participant_id']}".encode()).hexdigest()
            batch[name].append(copied)
    return batch


def rebase_audit(engine, table, tenant):
    """Maintain one tenant chain across the original and every historical copy."""
    from app.core.audit_hash import compute_audit_entry_hash
    tail = "GENESIS"
    with engine.begin() as conn:
        rows = conn.execute(select(table).where(table.c.tenant_id == tenant)
                            .order_by(table.c.created_at, table.c.id)).mappings().all()
        for row in rows:
            stamped = row["created_at"] - timedelta(days=90)
            digest = compute_audit_entry_hash(
                prev_hash=tail, entry_id=row["id"], tenant_id=tenant, actor_role=row["actor_role"],
                action=row["action"], resource_type=row["resource_type"], resource_id=row["resource_id"],
                metadata=row["metadata"], created_at=stamped,
            )
            conn.execute(table.update().where(table.c.id == row["id"]).values(
                created_at=stamped, prev_hash=tail, entry_hash=digest))
            tail = digest
    return tail


def clone_history(engine, tables, templates, catalog_ids, *, tenant, count, rng):
    """COPY whole lifecycle graphs in FK order; count includes the original graph."""
    from app.core.audit_hash import compute_audit_entry_hash
    from psycopg import Error
    from psycopg.types.json import Json
    if any(row["status"] not in {"completed", "failed_permanent"} for row in templates.get("job_runs", [])):
        raise ValueError("scale_clone_nonterminal_job")
    audit = next(table for table in tables if table.name == "audit_logs")
    tail = rebase_audit(engine, audit, tenant)
    inputs = identity_inputs(templates, tables, catalog_ids)
    for offset in range(1, count, 50):
        batch = {name: [] for name in templates}
        for number in range(offset, min(offset + 50, count)):
            ids = clone_ids(inputs, tenant=tenant, number=number, rng=rng)
            copied = clone_rows(templates, ids, age=timedelta(days=90 - 60 * number / count))
            copied.get("audit_logs", []).sort(key=lambda row: (row["created_at"], row["id"]))
            for row in copied.get("audit_logs", []):
                row["prev_hash"] = tail
                row["entry_hash"] = compute_audit_entry_hash(
                    prev_hash=tail, entry_id=row["id"], tenant_id=tenant, actor_role=row["actor_role"],
                    action=row["action"], resource_type=row["resource_type"], resource_id=row["resource_id"],
                    metadata=row["metadata"], created_at=row["created_at"],
                )
                tail = row["entry_hash"]
            for name, rows in copied.items():
                batch[name].extend(rows)
        with engine.begin() as conn, conn.connection.driver_connection.cursor() as cursor:
            for table in tables:
                if table.name not in batch:
                    continue
                columns = list(batch[table.name][0])
                quoted = ", ".join(f'"{column}"' for column in columns)
                try:
                    with cursor.copy(f'COPY "{table.name}" ({quoted}) FROM STDIN') as writer:
                        for row in batch[table.name]:
                            writer.write_row(tuple(Json(row[column]) if isinstance(table.c[column].type, JSON)
                                                   and row[column] is not None else row[column] for column in columns))
                except Error as exc:
                    # PostgreSQL error detail can contain the complete private row.
                    code = exc.diag.constraint_name or exc.sqlstate or "driver_error"
                    raise RuntimeError(f"scale_clone_copy_failed:{table.name}:{code}") from None
