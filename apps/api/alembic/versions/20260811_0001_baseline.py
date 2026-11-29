"""Create the complete disposable-database baseline.

This baseline replaces the pre-release migration chain through
``20260810_0089``. Existing databases are intentionally not upgradeable.

Revision ID: 20260811_0001
Revises: None
Create Date: 2026-08-11
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "20260811_0001"
down_revision = None
branch_labels = None
depends_on = None


TENANT_OWNED_TABLES: tuple[str, ...] = (
    "admin_policies",
    "appeal_requests",
    "assessment_participants",
    "assessment_runs",
    "assistant_feedback",
    "audit_logs",
    "business_context_packs",
    "calibration_adjudications",
    "calibration_cohorts",
    "calibration_scores",
    "candidate_workspace_artifact_revisions",
    "candidate_workspace_artifacts",
    "candidate_workspace_change_sets",
    "candidate_workspace_context_items",
    "candidate_workspace_messages",
    "candidate_workspace_staged_outputs",
    "candidate_workspace_tool_invocations",
    "case_datasets",
    "case_specs",
    "context_injection_traces",
    "deliverables",
    "email_deliveries",
    "email_delivery_events",
    "employer_session_views",
    "event_logs",
    "evidence_packets",
    "export_runs",
    "fairness_smoke_runs",
    "feedback_chat_messages",
    "generator_conversations",
    "generator_idempotency_ledger",
    "human_reviews",
    "interpretation_views",
    "job_attempts",
    "job_runs",
    "llm_call_records",
    "memory_chunks",
    "memory_entries",
    "oral_responses",
    "redteam_runs",
    "release_gate_snapshots",
    "reports",
    "review_queue",
    "rubrics",
    "score_results",
    "session_classified_actions",
    "session_segments",
    "score_runs",
    "session_memory_digests",
    "sessions",
    "source_packs",
    "sso_state",
    "submission_reviews",
    "task_families",
    "task_quality_signals",
    "tenant_configs",
    "workspace_dictation_recordings",
)

_GUC_PREDICATE = (
    "tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text"
)
_CURRENT_TENANT = "nullif(current_setting('app.current_tenant_id', true), '')::text"
_RUBRIC_ACCESS = (
    f"({_CURRENT_TENANT} IS NOT NULL AND "
    f"(owner_tenant_id IS NULL OR owner_tenant_id = {_CURRENT_TENANT}))"
)
_ASSESSMENT_LAUNCH_TOKEN_PREDICATE = (
    "launch_token_hash = "
    "nullif(current_setting('app.assessment_launch_token_hash', true), '')::text"
)
_EMAIL_PROVIDER_MESSAGE_PREDICATE = (
    "provider_message_id = "
    "nullif(current_setting('app.resend_provider_message_id', true), '')::text"
)

_CANDIDATE_WORKSPACE_REVISION_RETENTION_FN = """
CREATE OR REPLACE FUNCTION purge_candidate_workspace_revision_content(
    target_tenant_id TEXT,
    target_session_id TEXT
)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    purged_count INTEGER;
    session_created_at TIMESTAMPTZ;
    retention_ttl_days INTEGER;
    raw_content_opt_in BOOLEAN;
BEGIN
    IF target_tenant_id IS DISTINCT FROM
       nullif(current_setting('app.current_tenant_id', true), '')::text THEN
        RAISE EXCEPTION 'tenant context does not match retention target'
            USING ERRCODE = '42501';
    END IF;

    SELECT created_at,
           CASE
               WHEN policy ->> 'retention_ttl_days' ~ '^[1-9][0-9]*$'
               THEN (policy ->> 'retention_ttl_days')::INTEGER
               ELSE NULL
           END,
           COALESCE(policy ->> 'raw_content_opt_in', 'false') = 'true'
      INTO session_created_at, retention_ttl_days, raw_content_opt_in
      FROM public.sessions
     WHERE tenant_id = target_tenant_id
       AND id = target_session_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'retention target session not found'
            USING ERRCODE = '42501';
    END IF;
    IF NOT raw_content_opt_in
       OR retention_ttl_days IS NULL
       OR clock_timestamp() < session_created_at + make_interval(days => retention_ttl_days) THEN
        RAISE EXCEPTION 'candidate workspace revision retention has not expired'
            USING ERRCODE = '42501';
    END IF;

    UPDATE public.candidate_workspace_artifact_revisions
       SET content = NULL,
           content_purged_at = clock_timestamp()
     WHERE tenant_id = target_tenant_id
       AND session_id = target_session_id
       AND content IS NOT NULL;
    GET DIAGNOSTICS purged_count = ROW_COUNT;
    RETURN purged_count;
END;
$$;
REVOKE ALL ON FUNCTION purge_candidate_workspace_revision_content(
    TEXT, TEXT
) FROM PUBLIC;
"""

_INCREMENTAL_TRIGGER_FN = """
CREATE OR REPLACE FUNCTION refresh_job_dispatch_summary()
RETURNS TRIGGER AS $$
DECLARE
    affected_tenant TEXT;
    pending_delta INTEGER := 0;
    running_delta INTEGER := 0;
    latest_pending TIMESTAMPTZ;
    earliest_running_lease TIMESTAMPTZ;
BEGIN
    affected_tenant := COALESCE(NEW.tenant_id, OLD.tenant_id);

    IF TG_OP = 'INSERT' THEN
        pending_delta := CASE WHEN NEW.status IN ('pending', 'retrying') THEN 1 ELSE 0 END;
        running_delta := CASE WHEN NEW.status = 'running' THEN 1 ELSE 0 END;
    ELSIF TG_OP = 'DELETE' THEN
        pending_delta := CASE WHEN OLD.status IN ('pending', 'retrying') THEN -1 ELSE 0 END;
        running_delta := CASE WHEN OLD.status = 'running' THEN -1 ELSE 0 END;
    ELSE
        pending_delta :=
            CASE WHEN NEW.status IN ('pending', 'retrying') THEN 1 ELSE 0 END
            - CASE WHEN OLD.status IN ('pending', 'retrying') THEN 1 ELSE 0 END;
        running_delta :=
            CASE WHEN NEW.status = 'running' THEN 1 ELSE 0 END
            - CASE WHEN OLD.status = 'running' THEN 1 ELSE 0 END;
    END IF;

    SELECT updated_at
    INTO latest_pending
    FROM job_runs
    WHERE tenant_id = affected_tenant
      AND status IN ('pending', 'retrying')
    ORDER BY updated_at DESC
    LIMIT 1;

    SELECT lease_expires_at
    INTO earliest_running_lease
    FROM job_runs
    WHERE tenant_id = affected_tenant
      AND status = 'running'
      AND lease_expires_at IS NOT NULL
    ORDER BY lease_expires_at
    LIMIT 1;

    INSERT INTO job_dispatch_summary (
        tenant_id,
        pending_count,
        running_count,
        last_pending_at,
        earliest_lease_expires_at,
        updated_at
    )
    VALUES (
        affected_tenant,
        GREATEST(pending_delta, 0),
        GREATEST(running_delta, 0),
        latest_pending,
        earliest_running_lease,
        NOW()
    )
    ON CONFLICT (tenant_id) DO UPDATE
        SET pending_count = GREATEST(
                0,
                job_dispatch_summary.pending_count + pending_delta
            ),
            running_count = GREATEST(
                0,
                job_dispatch_summary.running_count + running_delta
            ),
            last_pending_at = latest_pending,
            earliest_lease_expires_at = earliest_running_lease,
            updated_at = NOW();
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
"""


def _enable_rls() -> None:
    for table in TENANT_OWNED_TABLES:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
        op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
        if table == "rubrics":
            continue
        op.execute(
            f'CREATE POLICY "tenant_select" ON "{table}" '
            f"FOR SELECT USING ({_GUC_PREDICATE})"
        )
        op.execute(
            f'CREATE POLICY "tenant_insert" ON "{table}" '
            f"FOR INSERT WITH CHECK ({_GUC_PREDICATE})"
        )
        if table != "event_logs":
            op.execute(
                f'CREATE POLICY "tenant_update" ON "{table}" FOR UPDATE '
                f"USING ({_GUC_PREDICATE}) WITH CHECK ({_GUC_PREDICATE})"
            )
            op.execute(
                f'CREATE POLICY "tenant_delete" ON "{table}" '
                f"FOR DELETE USING ({_GUC_PREDICATE})"
            )

    op.execute(
        'CREATE POLICY "rubric_tenant_select" ON "rubrics" '
        f"FOR SELECT USING ({_RUBRIC_ACCESS})"
    )
    op.execute(
        'CREATE POLICY "rubric_tenant_insert" ON "rubrics" '
        f"FOR INSERT WITH CHECK ({_RUBRIC_ACCESS})"
    )
    op.execute(
        'CREATE POLICY "rubric_tenant_update" ON "rubrics" '
        f"FOR UPDATE USING ({_RUBRIC_ACCESS}) WITH CHECK ({_RUBRIC_ACCESS})"
    )
    op.execute(
        'CREATE POLICY "rubric_tenant_delete" ON "rubrics" '
        f"FOR DELETE USING ({_RUBRIC_ACCESS})"
    )
    op.execute(
        'CREATE POLICY "assessment_participant_launch_token_select" '
        'ON "assessment_participants" FOR SELECT '
        f"USING ({_ASSESSMENT_LAUNCH_TOKEN_PREDICATE})"
    )
    op.execute(
        'CREATE POLICY "email_deliveries_provider_message_select" '
        'ON "email_deliveries" FOR SELECT '
        f"USING ({_EMAIL_PROVIDER_MESSAGE_PREDICATE})"
    )


def _create_dispatch_summary_triggers() -> None:
    op.execute(_INCREMENTAL_TRIGGER_FN)
    op.execute(
        """
        CREATE TRIGGER job_runs_dispatch_summary_ins
        AFTER INSERT ON job_runs
        FOR EACH ROW EXECUTE FUNCTION refresh_job_dispatch_summary();
        """
    )
    op.execute(
        """
        CREATE TRIGGER job_runs_dispatch_summary_upd
        AFTER UPDATE OF status, next_attempt_at, lease_owner, lease_expires_at ON job_runs
        FOR EACH ROW EXECUTE FUNCTION refresh_job_dispatch_summary();
        """
    )
    op.execute(
        """
        CREATE TRIGGER job_runs_dispatch_summary_del
        AFTER DELETE ON job_runs
        FOR EACH ROW EXECUTE FUNCTION refresh_job_dispatch_summary();
        """
    )


def _create_candidate_workspace_revision_retention_function() -> None:
    op.execute(_CANDIDATE_WORKSPACE_REVISION_RETENTION_FN)


def upgrade() -> None:
    op.create_table('admin_policies',
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('raw_content_default_opt_in', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('default_retention_ttl_days', sa.Integer(), server_default='30', nullable=False),
    sa.Column('max_retention_ttl_days', sa.Integer(), server_default='90', nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('tenant_id')
    )

    op.create_table('analytics_ai_call_summaries',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('cohort_id', sa.String(length=64), nullable=False),
    sa.Column('agent_type', sa.String(length=32), nullable=False),
    sa.Column('resolved_model', sa.String(length=128), nullable=False),
    sa.Column('latency_ms', sa.Integer(), nullable=True),
    sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_analytics_ai_call_summaries_agent_type', 'analytics_ai_call_summaries', ['agent_type'], unique=False)

    op.create_index('ix_analytics_ai_call_summaries_cohort_id', 'analytics_ai_call_summaries', ['cohort_id'], unique=False)

    op.create_index('ix_analytics_ai_call_summaries_recorded_at', 'analytics_ai_call_summaries', ['recorded_at'], unique=False)

    op.create_index('ix_analytics_ai_call_summaries_resolved_model', 'analytics_ai_call_summaries', ['resolved_model'], unique=False)

    op.create_table('analytics_delivery_events',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('event_type', sa.String(length=64), nullable=False),
    sa.Column('source_table', sa.String(length=128), nullable=False),
    sa.Column('source_id', sa.String(length=36), nullable=False),
    sa.Column('payload', sa.JSON(), server_default='{}', nullable=False),
    sa.Column('status', sa.String(length=16), server_default='pending', nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('next_attempt_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('lock_id', sa.String(length=64), nullable=True),
    sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('source_table', 'source_id', name='uq_analytics_delivery_source')
    )

    op.create_index('ix_analytics_delivery_due', 'analytics_delivery_events', ['status', 'next_attempt_at'], unique=False)

    op.create_index('ix_analytics_delivery_events_event_type', 'analytics_delivery_events', ['event_type'], unique=False)

    op.create_index('ix_analytics_delivery_events_next_attempt_at', 'analytics_delivery_events', ['next_attempt_at'], unique=False)

    op.create_index('ix_analytics_delivery_events_source_id', 'analytics_delivery_events', ['source_id'], unique=False)

    op.create_index('ix_analytics_delivery_events_source_table', 'analytics_delivery_events', ['source_table'], unique=False)

    op.create_index('ix_analytics_delivery_events_status', 'analytics_delivery_events', ['status'], unique=False)

    op.create_index('ix_analytics_delivery_lock', 'analytics_delivery_events', ['status', 'locked_until'], unique=False)

    op.create_table('analytics_review_overrides',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('cohort_id', sa.String(length=64), nullable=False),
    sa.Column('override_direction', sa.String(length=16), nullable=False),
    sa.Column('dimension_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_analytics_review_overrides_cohort_id', 'analytics_review_overrides', ['cohort_id'], unique=False)

    op.create_index('ix_analytics_review_overrides_recorded_at', 'analytics_review_overrides', ['recorded_at'], unique=False)

    op.create_table('analytics_score_completions',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('cohort_id', sa.String(length=64), nullable=False),
    sa.Column('scorer_version', sa.String(length=64), nullable=False),
    sa.Column('rubric_version', sa.String(length=64), nullable=False),
    sa.Column('rubric_owner_kind', sa.String(length=16), nullable=False),
    sa.Column('overall_score', sa.Float(), nullable=True),
    sa.Column('needs_human_review', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('rubric_record_id', sa.String(length=36), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_analytics_score_completions_cohort_id', 'analytics_score_completions', ['cohort_id'], unique=False)

    op.create_index('ix_analytics_score_completions_completed_at', 'analytics_score_completions', ['completed_at'], unique=False)

    op.create_index('ix_analytics_score_completions_rubric_record_id', 'analytics_score_completions', ['rubric_record_id'], unique=False)

    op.create_table('analytics_session_submissions',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('cohort_id', sa.String(length=64), nullable=False),
    sa.Column('case_key', sa.String(length=128), nullable=False),
    sa.Column('case_version', sa.String(length=64), nullable=False),
    sa.Column('duration_seconds', sa.Integer(), nullable=True),
    sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_analytics_session_submissions_case_key', 'analytics_session_submissions', ['case_key'], unique=False)

    op.create_index('ix_analytics_session_submissions_cohort_id', 'analytics_session_submissions', ['cohort_id'], unique=False)

    op.create_index('ix_analytics_session_submissions_submitted_at', 'analytics_session_submissions', ['submitted_at'], unique=False)

    op.create_table('audit_logs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('actor_role', sa.String(length=64), nullable=False),
    sa.Column('action', sa.String(length=64), nullable=False),
    sa.Column('resource_type', sa.String(length=64), nullable=False),
    sa.Column('resource_id', sa.String(length=100), nullable=False),
    sa.Column('metadata', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('prev_hash', sa.String(length=64), nullable=False),
    sa.Column('entry_hash', sa.String(length=64), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'prev_hash', name='uq_audit_logs_tenant_prev_hash')
    )

    op.create_index('ix_audit_logs_action', 'audit_logs', ['action'], unique=False)

    op.create_index('ix_audit_logs_actor_role', 'audit_logs', ['actor_role'], unique=False)

    op.create_index('ix_audit_logs_entry_hash', 'audit_logs', ['entry_hash'], unique=False)

    op.create_index('ix_audit_logs_resource_type', 'audit_logs', ['resource_type'], unique=False)

    op.create_index('ix_audit_logs_tenant_id', 'audit_logs', ['tenant_id'], unique=False)

    op.create_table('business_context_packs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('role_focus', sa.Text(), nullable=False),
    sa.Column('job_description', sa.Text(), nullable=False),
    sa.Column('examples', sa.JSON(), nullable=False),
    sa.Column('constraints', sa.JSON(), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('role_context', sa.JSON(), nullable=False),
    sa.Column('core_task_description', sa.Text(), nullable=False),
    sa.Column('materials_hints', sa.JSON(), nullable=False),
    sa.Column('field_provenance', sa.JSON(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_business_context_packs_tenant_id_id')
    )

    op.create_index('ix_business_context_packs_tenant_id', 'business_context_packs', ['tenant_id'], unique=False)

    op.create_table('calibration_cohorts',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('cohort_id', sa.String(length=100), nullable=False),
    sa.Column('label', sa.String(length=255), nullable=False),
    sa.Column('case_id', sa.String(length=36), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'cohort_id', name='uq_calibration_cohorts_tenant_cohort')
    )

    op.create_index('ix_calibration_cohorts_cohort_id', 'calibration_cohorts', ['cohort_id'], unique=False)

    op.create_index('ix_calibration_cohorts_tenant_cohort', 'calibration_cohorts', ['tenant_id', 'cohort_id'], unique=False)

    op.create_index('ix_calibration_cohorts_tenant_id', 'calibration_cohorts', ['tenant_id'], unique=False)

    op.create_table('case_specs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('context_pack_id', sa.String(length=36), nullable=True),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('scenario', sa.Text(), nullable=False),
    sa.Column('artifacts', sa.JSON(), nullable=False),
    sa.Column('metrics', sa.JSON(), nullable=False),
    sa.Column('allowed_tools', sa.JSON(), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('version', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('simulator_template_id', sa.String(length=128), nullable=True),
    sa.Column('simulator_block_ids', sa.JSON(), nullable=False),
    sa.Column('simulator_tool_ids', sa.JSON(), nullable=False),
    sa.Column('assessment_format', sa.String(length=64), server_default='analysis_simulation', nullable=False),
    sa.Column('datasets', sa.JSON(), nullable=False),
    sa.Column('parts', sa.JSON(), nullable=False),
    sa.Column('blueprint_summary', sa.JSON(), nullable=False),
    sa.Column('blueprint_validation', sa.JSON(), nullable=False),
    sa.Column('source_pack_id', sa.String(length=36), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_case_specs_tenant_id_id')
    )

    op.create_index('ix_case_specs_source_pack_id', 'case_specs', ['source_pack_id'], unique=False)

    op.create_index('ix_case_specs_tenant_id', 'case_specs', ['tenant_id'], unique=False)

    op.create_table('fairness_smoke_runs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('scope', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('summary', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('created_by', sa.String(length=100), nullable=True),
    sa.Column('submitted_job_id', sa.String(length=36), nullable=True),
    sa.Column('request_id', sa.String(length=64), nullable=True),
    sa.Column('target_session_id', sa.String(length=36), nullable=True),
    sa.Column('evidence_refs', sa.JSON(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_fairness_smoke_runs_status', 'fairness_smoke_runs', ['status'], unique=False)

    op.create_index('ix_fairness_smoke_runs_submitted_job_id', 'fairness_smoke_runs', ['submitted_job_id'], unique=False)

    op.create_index('ix_fairness_smoke_runs_target_session_id', 'fairness_smoke_runs', ['target_session_id'], unique=False)

    op.create_index('ix_fairness_smoke_runs_tenant_id', 'fairness_smoke_runs', ['tenant_id'], unique=False)

    op.create_table('generator_idempotency_ledger',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('operation', sa.String(length=64), nullable=False),
    sa.Column('key', sa.String(length=255), nullable=False),
    sa.Column('fingerprint', sa.String(length=64), nullable=False),
    sa.Column('job_id', sa.String(length=36), nullable=True),
    sa.Column('result_ref', sa.String(length=36), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_generator_idempotency_ledger_tenant_id_id'),
    sa.UniqueConstraint('tenant_id', 'operation', 'key', name='uq_generator_idempotency_operation_key')
    )

    op.create_index('ix_generator_idempotency_ledger_tenant_id', 'generator_idempotency_ledger', ['tenant_id'], unique=False)

    op.create_table('idempotency_cache',
    sa.Column('scope', sa.String(length=255), nullable=False),
    sa.Column('key', sa.String(length=255), nullable=False),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('scope', 'key')
    )

    op.create_table('job_dispatch_summary',
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('pending_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_pending_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('running_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('earliest_lease_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('tenant_id')
    )

    op.create_table('job_runs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('created_by', sa.String(length=100), nullable=False),
    sa.Column('job_type', sa.String(length=64), nullable=False),
    sa.Column('target_type', sa.String(length=64), nullable=False),
    sa.Column('target_id', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('request_payload', sa.JSON(), nullable=False),
    sa.Column('result_payload', sa.JSON(), nullable=True),
    sa.Column('error_code', sa.String(length=64), nullable=True),
    sa.Column('error_detail', sa.Text(), nullable=True),
    sa.Column('attempt_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('max_attempts', sa.Integer(), server_default='3', nullable=False),
    sa.Column('idempotency_scope', sa.String(length=255), nullable=True),
    sa.Column('idempotency_key', sa.String(length=255), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('next_attempt_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('lease_owner', sa.String(length=100), nullable=True),
    sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_job_runs_tenant_id_id')
    )

    op.create_index('ix_job_runs_dispatch_pending_updated', 'job_runs', ['tenant_id', 'updated_at'], unique=False, postgresql_where=sa.text("status IN ('pending', 'retrying')"))

    op.create_index('ix_job_runs_dispatch_running_lease', 'job_runs', ['tenant_id', 'lease_expires_at'], unique=False, postgresql_where=sa.text("status = 'running' AND lease_expires_at IS NOT NULL"))

    op.create_index('ix_job_runs_job_type', 'job_runs', ['job_type'], unique=False)

    op.create_index('ix_job_runs_ready_pending', 'job_runs', ['tenant_id', 'created_at', 'id'], unique=False, postgresql_where=sa.text("status = 'pending'"))

    op.create_index('ix_job_runs_ready_retrying', 'job_runs', ['tenant_id', 'next_attempt_at', 'created_at', 'id'], unique=False, postgresql_where=sa.text("status = 'retrying' AND next_attempt_at IS NOT NULL"))

    op.create_index('ix_job_runs_ready_running', 'job_runs', ['tenant_id', 'lease_expires_at', 'created_at', 'id'], unique=False, postgresql_where=sa.text("status = 'running' AND lease_expires_at IS NOT NULL"))

    op.create_index('ix_job_runs_status', 'job_runs', ['status'], unique=False)

    op.create_index('ix_job_runs_tenant_id', 'job_runs', ['tenant_id'], unique=False)

    op.create_table('llm_accounting_rejections',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('agent_type', sa.String(length=32), nullable=False),
    sa.Column('provider', sa.String(length=64), nullable=False),
    sa.Column('model_id_called', sa.String(length=128), nullable=False),
    sa.Column('model_id_served', sa.String(length=128), nullable=False),
    sa.Column('reason', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("reason = 'missing_context'", name='ck_llm_accounting_rejections_reason'),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_llm_accounting_rejections_reason_created', 'llm_accounting_rejections', ['reason', 'created_at'], unique=False)

    op.create_table('memberships',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('user_id', sa.String(length=100), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('role', sa.String(length=64), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_memberships_role', 'memberships', ['role'], unique=False)

    op.create_index('ix_memberships_tenant_id', 'memberships', ['tenant_id'], unique=False)

    op.create_index('ix_memberships_user_id', 'memberships', ['user_id'], unique=False)

    op.create_table('memory_entries',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('layer', sa.String(length=32), nullable=False),
    sa.Column('source_entity_type', sa.String(length=64), nullable=False),
    sa.Column('source_entity_id', sa.String(length=64), nullable=False),
    sa.Column('source_type', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('visibility_scope', sa.JSON(), nullable=False),
    sa.Column('created_by', sa.String(length=100), nullable=True),
    sa.Column('reviewed_by', sa.String(length=100), nullable=True),
    sa.Column('policy_version', sa.String(length=32), nullable=True),
    sa.Column('change_reason', sa.Text(), nullable=True),
    sa.Column('text_content', sa.Text(), nullable=False),
    sa.Column('metadata_json', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_memory_entries_tenant_id_id')
    )

    op.create_index('ix_memory_entries_layer', 'memory_entries', ['layer'], unique=False)

    op.create_index('ix_memory_entries_source_entity_id', 'memory_entries', ['source_entity_id'], unique=False)

    op.create_index('ix_memory_entries_source_entity_type', 'memory_entries', ['source_entity_type'], unique=False)

    op.create_index('ix_memory_entries_status', 'memory_entries', ['status'], unique=False)

    op.create_index('ix_memory_entries_tenant_id', 'memory_entries', ['tenant_id'], unique=False)

    op.create_table('org_invites',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=False),
    sa.Column('role', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('invited_by_user_id', sa.String(length=100), nullable=True),
    sa.Column('accepted_by_user_id', sa.String(length=100), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('accepted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('invite_token_hash', sa.String(length=64), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_org_invites_email', 'org_invites', ['email'], unique=False)

    op.create_index('ix_org_invites_invite_token_hash', 'org_invites', ['invite_token_hash'], unique=True)

    op.create_index('ix_org_invites_status', 'org_invites', ['status'], unique=False)

    op.create_index('ix_org_invites_tenant_id', 'org_invites', ['tenant_id'], unique=False)

    op.create_table('organizations',
    sa.Column('id', sa.String(length=100), nullable=False),
    sa.Column('slug', sa.String(length=120), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_organizations_slug', 'organizations', ['slug'], unique=True)

    op.create_table('platform_operator_audit_logs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('actor_subject', sa.String(length=255), nullable=False),
    sa.Column('action', sa.String(length=128), nullable=False),
    sa.Column('outcome', sa.String(length=16), nullable=False),
    sa.Column('target_tenant_id', sa.String(length=100), nullable=True),
    sa.Column('request_id', sa.String(length=255), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('prev_hash', sa.String(length=64), nullable=False),
    sa.Column('entry_hash', sa.String(length=64), nullable=False),
    sa.CheckConstraint("outcome IN ('success', 'denied', 'unavailable', 'error')", name='ck_platform_operator_audit_logs_outcome'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('prev_hash', name='uq_platform_operator_audit_logs_prev_hash')
    )

    op.create_index('ix_platform_operator_audit_logs_action_created', 'platform_operator_audit_logs', ['action', 'created_at'], unique=False)

    op.create_index('ix_platform_operator_audit_logs_actor_created', 'platform_operator_audit_logs', ['actor_subject', 'created_at'], unique=False)

    op.create_index('ix_platform_operator_audit_logs_entry_hash', 'platform_operator_audit_logs', ['entry_hash'], unique=False)

    op.create_index('ix_platform_operator_audit_logs_target_tenant_created', 'platform_operator_audit_logs', ['target_tenant_id', 'created_at'], unique=False)

    op.create_table('redteam_runs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('target_type', sa.String(length=64), nullable=False),
    sa.Column('target_id', sa.String(length=36), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('findings', sa.JSON(), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('created_by', sa.String(length=100), nullable=True),
    sa.Column('submitted_job_id', sa.String(length=36), nullable=True),
    sa.Column('request_id', sa.String(length=64), nullable=True),
    sa.Column('evidence_refs', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_redteam_runs_submitted_job_id', 'redteam_runs', ['submitted_job_id'], unique=False)

    op.create_index('ix_redteam_runs_tenant_id', 'redteam_runs', ['tenant_id'], unique=False)

    op.create_table('release_gate_snapshots',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('gate_id', sa.String(length=128), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('detail', sa.Text(), nullable=False),
    sa.Column('generated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('manifest_path', sa.Text(), nullable=True),
    sa.Column('manifest_schema', sa.String(length=128), nullable=True),
    sa.Column('max_age_hours', sa.Float(), server_default='48', nullable=False),
    sa.Column('git_sha', sa.String(length=64), nullable=True),
    sa.Column('run_id', sa.String(length=128), nullable=True),
    sa.Column('task_family_id', sa.String(length=128), nullable=True),
    sa.Column('session_count', sa.Integer(), server_default='0', nullable=False),
    sa.Column('source', sa.String(length=64), server_default='manifest', nullable=False),
    sa.Column('metadata', sa.JSON(), server_default='{}', nullable=False),
    sa.Column('updated_by_user_id', sa.String(length=100), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'gate_id', name='uq_release_gate_snapshots_tenant_gate')
    )

    op.create_index('ix_release_gate_snapshots_gate_id', 'release_gate_snapshots', ['gate_id'], unique=False)

    op.create_index('ix_release_gate_snapshots_status', 'release_gate_snapshots', ['status'], unique=False)

    op.create_index('ix_release_gate_snapshots_tenant_id', 'release_gate_snapshots', ['tenant_id'], unique=False)

    op.create_index('ix_release_gate_snapshots_tenant_status', 'release_gate_snapshots', ['tenant_id', 'status'], unique=False)

    op.create_table('rubrics',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('dimensions', sa.JSON(), nullable=False),
    sa.Column('failure_modes', sa.JSON(), nullable=False),
    sa.Column('version', sa.String(length=32), nullable=False),
    sa.Column('owner_tenant_id', sa.String(length=100), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_rubrics_owner_tenant_id', 'rubrics', ['owner_tenant_id'], unique=False)

    op.create_table('source_packs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('source_type', sa.String(length=64), nullable=False),
    sa.Column('materials', sa.JSON(), nullable=False),
    sa.Column('permissions', sa.JSON(), nullable=False),
    sa.Column('retention_ttl_days', sa.Integer(), nullable=True),
    sa.Column('reviewer_note_visibility', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('review_note', sa.Text(), nullable=True),
    sa.Column('approved_by', sa.String(length=100), nullable=True),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_source_packs_tenant_id_id')
    )

    op.create_index('ix_source_packs_source_type', 'source_packs', ['source_type'], unique=False)

    op.create_index('ix_source_packs_status', 'source_packs', ['status'], unique=False)

    op.create_index('ix_source_packs_tenant_id', 'source_packs', ['tenant_id'], unique=False)

    op.create_index('ix_source_packs_tenant_status', 'source_packs', ['tenant_id', 'status'], unique=False)

    op.create_table('sso_state',
    sa.Column('jti', sa.String(length=64), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('code_verifier', sa.String(length=128), nullable=False),
    sa.Column('nonce', sa.String(length=64), nullable=False),
    sa.Column('redirect_after_path', sa.String(length=512), server_default='/dashboard', nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('jti')
    )

    op.create_index('ix_sso_state_tenant_id', 'sso_state', ['tenant_id'], unique=False)

    op.create_table('synthetic_staff_access',
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('user_id', sa.String(length=100), nullable=False),
    sa.Column('membership_id', sa.String(length=36), nullable=False),
    sa.Column('issued_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('tenant_id')
    )

    op.create_index('ix_synthetic_staff_access_membership_id', 'synthetic_staff_access', ['membership_id'], unique=False)

    op.create_index('ix_synthetic_staff_access_token_hash', 'synthetic_staff_access', ['token_hash'], unique=True)

    op.create_index('ix_synthetic_staff_access_user_id', 'synthetic_staff_access', ['user_id'], unique=False)

    op.create_table('tenant_configs',
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('config_version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('schema_version', sa.String(length=32), server_default='v1', nullable=False),
    sa.Column('status', sa.String(length=32), server_default='active', nullable=False),
    sa.Column('isolation_tier', sa.String(length=32), server_default='shared', nullable=False),
    sa.Column('data_residency', sa.String(length=32), server_default='us', nullable=False),
    sa.Column('branding', sa.JSON(), nullable=False),
    sa.Column('ai_policy', sa.JSON(), nullable=False),
    sa.Column('review_policy', sa.JSON(), nullable=False),
    sa.Column('sso_config', sa.JSON(), nullable=False),
    sa.Column('integration_config', sa.JSON(), nullable=False),
    sa.Column('updated_by_user_id', sa.String(length=100), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.PrimaryKeyConstraint('tenant_id')
    )

    op.create_table('tenant_databases',
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('connection_url', sa.String(length=1024), nullable=False),
    sa.Column('kms_key_id', sa.String(length=255), nullable=True),
    sa.Column('provisioned_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('tenant_id')
    )

    op.create_table('tenant_public_profiles',
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('display_name', sa.String(length=255), server_default='', nullable=False),
    sa.Column('branding', sa.JSON(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('tenant_id')
    )

    op.create_table('users',
    sa.Column('id', sa.String(length=100), nullable=False),
    sa.Column('email', sa.String(length=255), nullable=False),
    sa.Column('display_name', sa.String(length=255), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_users_email', 'users', ['email'], unique=True)

    op.create_table('worker_heartbeats',
    sa.Column('worker_id', sa.String(length=100), nullable=False),
    sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('last_job_id', sa.String(length=36), nullable=True),
    sa.PrimaryKeyConstraint('worker_id')
    )

    op.create_index('ix_worker_heartbeats_last_seen_at', 'worker_heartbeats', ['last_seen_at'], unique=False)

    op.create_table('case_datasets',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('case_id', sa.String(length=36), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('row_count', sa.Integer(), nullable=False),
    sa.Column('file_path', sa.String(length=512), nullable=False),
    sa.Column('schema_json', sa.JSON(), nullable=False),
    sa.Column('precomputed_queries', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'case_id'], ['case_specs.tenant_id', 'case_specs.id'], name='fk_case_datasets_case_tenant'),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_case_datasets_case_id', 'case_datasets', ['case_id'], unique=False)

    op.create_index('ix_case_datasets_tenant_id', 'case_datasets', ['tenant_id'], unique=False)

    op.create_table('generator_conversations',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('created_by', sa.String(length=100), nullable=False),
    sa.Column('business_context_pack_id', sa.String(length=36), nullable=True),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('turns', sa.JSON(), nullable=False),
    sa.Column('slots', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'business_context_pack_id'], ['business_context_packs.tenant_id', 'business_context_packs.id'], name='fk_generator_conversations_tenant_pack', ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_generator_conversations_tenant_id_id')
    )

    op.create_index('ix_generator_conversations_tenant_business_context_pack', 'generator_conversations', ['tenant_id', 'business_context_pack_id'], unique=False)

    op.create_index('ix_generator_conversations_tenant_id', 'generator_conversations', ['tenant_id'], unique=False)

    op.create_table('job_attempts',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('job_id', sa.String(length=36), nullable=False),
    sa.Column('attempt_no', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('error_code', sa.String(length=64), nullable=True),
    sa.Column('error_detail', sa.Text(), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'job_id'], ['job_runs.tenant_id', 'job_runs.id'], name='fk_job_attempts_job_tenant'),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_job_attempts_job_id', 'job_attempts', ['job_id'], unique=False)

    op.create_index('ix_job_attempts_tenant_id', 'job_attempts', ['tenant_id'], unique=False)

    op.create_table('memory_chunks',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('memory_entry_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('chunk_index', sa.Integer(), nullable=False),
    sa.Column('text_content', sa.Text(), nullable=False),
    sa.Column('metadata_json', sa.JSON(), nullable=False),
    sa.Column('fts_document', sa.Text(), nullable=False),
    sa.Column('embedding', sa.JSON(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'memory_entry_id'], ['memory_entries.tenant_id', 'memory_entries.id'], name='fk_memory_chunks_entry_tenant'),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_memory_chunks_memory_entry_id', 'memory_chunks', ['memory_entry_id'], unique=False)

    op.create_index('ix_memory_chunks_tenant_entry', 'memory_chunks', ['tenant_id', 'memory_entry_id'], unique=False)

    op.create_index('ix_memory_chunks_tenant_id', 'memory_chunks', ['tenant_id'], unique=False)

    op.create_table('task_families',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('case_id', sa.String(length=36), nullable=False),
    sa.Column('variants', sa.JSON(), nullable=False),
    sa.Column('rubric_id', sa.String(length=36), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('activated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('generation_diagnostics', sa.JSON(), nullable=False),
    sa.Column('scoring_config', sa.JSON(), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('template_lifecycle_status', sa.String(length=32), server_default='draft', nullable=False),
    sa.Column('validity_review', sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    sa.Column('governance_policy', sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    sa.Column('flow_config', sa.JSON(), server_default='{"attempt_mode":"single_attempt","allow_single_attempt":true,"attempts":[{"key":"attempt_1","task_variant_id":null,"pack_variant":"baseline","source_pack_id":null,"rubric_behavior":"baseline","rubric_id":null}]}', nullable=False),
    sa.Column('data_pack_contract_version', sa.String(length=32), server_default='1.0', nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'case_id'], ['case_specs.tenant_id', 'case_specs.id'], name='fk_task_families_case_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_task_families_tenant_id_id')
    )

    op.create_index('ix_task_families_case_id', 'task_families', ['case_id'], unique=False)

    op.create_index('ix_task_families_rubric_id', 'task_families', ['rubric_id'], unique=False)

    op.create_index('ix_task_families_tenant_id', 'task_families', ['tenant_id'], unique=False)

    op.create_table('user_identities',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('user_id', sa.String(length=100), nullable=False),
    sa.Column('provider_identity', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('provider_identity', name='uq_user_identities_provider_identity')
    )

    op.create_index('ix_user_identities_user_id', 'user_identities', ['user_id'], unique=False)

    op.create_table('assessment_runs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('created_by', sa.String(length=100), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('panel_study', sa.Boolean(), nullable=False),
    sa.Column('task_family_id', sa.String(length=36), nullable=False),
    sa.Column('attempt_keys', sa.JSON(), server_default=sa.text("'[]'"), nullable=False),
    sa.Column('policy', sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'task_family_id'], ['task_families.tenant_id', 'task_families.id'], name='fk_assessment_runs_task_family_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_assessment_runs_tenant_id_id')
    )

    op.create_index('ix_assessment_runs_status', 'assessment_runs', ['status'], unique=False)

    op.create_index('ix_assessment_runs_task_family_id', 'assessment_runs', ['task_family_id'], unique=False)

    op.create_index('ix_assessment_runs_tenant_id', 'assessment_runs', ['tenant_id'], unique=False)

    op.create_index('ix_assessment_runs_tenant_task_family', 'assessment_runs', ['tenant_id', 'task_family_id'], unique=False)

    op.create_table('sessions',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('task_family_id', sa.String(length=36), nullable=False),
    sa.Column('candidate_id', sa.String(length=100), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('policy', sa.JSON(), nullable=False),
    sa.Column('feedback_instance_content', sa.JSON(), nullable=True),
    sa.Column('final_response', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('config_snapshot', sa.JSON(), server_default='{}', nullable=False),
    sa.Column('tool_version_at_decision', sa.String(length=64), nullable=True),
    sa.Column('notice_delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('raw_content_purged_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('simulation_spec_id', sa.String(length=128), nullable=True),
    sa.Column('simulation_spec_version', sa.String(length=64), nullable=True),
    sa.Column('instrument_snapshot', sa.JSON(), server_default=sa.text("'{}'"), nullable=False),
    sa.Column('is_preview', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'task_family_id'], ['task_families.tenant_id', 'task_families.id'], name='fk_sessions_task_family_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_sessions_tenant_id_id')
    )

    op.create_index('ix_sessions_candidate_id', 'sessions', ['candidate_id'], unique=False)

    op.create_index('ix_sessions_task_family_id', 'sessions', ['task_family_id'], unique=False)

    op.create_index('ix_sessions_tenant_id', 'sessions', ['tenant_id'], unique=False)

    op.create_index('ix_sessions_tenant_task_family', 'sessions', ['tenant_id', 'task_family_id'], unique=False)

    op.create_table('task_quality_signals',
    sa.Column('task_family_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('variant_count', sa.Integer(), nullable=False),
    sa.Column('diversity_score', sa.Float(), nullable=False),
    sa.Column('clarity_score', sa.Float(), nullable=False),
    sa.Column('realism_score', sa.Float(), nullable=False),
    sa.Column('variant_stability_score', sa.Float(), nullable=False),
    sa.Column('admin_acceptance_rate', sa.Float(), nullable=False),
    sa.Column('mean_edit_distance', sa.Float(), nullable=False),
    sa.Column('rubric_leakage_detected', sa.Boolean(), nullable=False),
    sa.Column('quality_score', sa.Float(), nullable=False),
    sa.Column('evaluated_by_role', sa.String(length=64), nullable=True),
    sa.Column('evaluated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('diversity_fail_reason', sa.String(length=128), nullable=True),
    sa.Column('leakage_rule_hits', sa.JSON(), nullable=False),
    sa.Column('grounding_coverage_score', sa.Float(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'task_family_id'], ['task_families.tenant_id', 'task_families.id'], name='fk_task_quality_signals_task_family_tenant'),
    sa.PrimaryKeyConstraint('task_family_id')
    )

    op.create_index('ix_task_quality_signals_tenant_id', 'task_quality_signals', ['tenant_id'], unique=False)

    op.create_index('ix_task_quality_signals_tenant_task_family', 'task_quality_signals', ['tenant_id', 'task_family_id'], unique=False)

    op.create_table('appeal_requests',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('candidate_id', sa.String(length=100), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=32), server_default='submitted', nullable=False),
    sa.Column('resolution_note', sa.Text(), nullable=True),
    sa.Column('resolved_by', sa.String(length=100), nullable=True),
    sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_appeal_requests_session_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_appeal_requests_tenant_id_id')
    )

    op.create_index(op.f('ix_appeal_requests_candidate_id'), 'appeal_requests', ['candidate_id'], unique=False)

    op.create_index(op.f('ix_appeal_requests_session_id'), 'appeal_requests', ['session_id'], unique=False)

    op.create_index(op.f('ix_appeal_requests_tenant_id'), 'appeal_requests', ['tenant_id'], unique=False)

    op.create_index('ix_appeal_requests_tenant_session', 'appeal_requests', ['tenant_id', 'session_id'], unique=False)

    op.create_index('ix_appeal_requests_tenant_status', 'appeal_requests', ['tenant_id', 'status'], unique=False)

    op.create_table('assessment_participants',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('run_id', sa.String(length=36), nullable=True),
    sa.Column('session_id', sa.String(length=36), nullable=True),
    sa.Column('participant_label', sa.String(length=255), nullable=False),
    sa.Column('participant_email', sa.String(length=255), nullable=False),
    sa.Column('launch_token_hash', sa.String(length=64), nullable=False),
    sa.Column('launch_metadata', sa.JSON(), nullable=False),
    sa.Column('score_job_id', sa.String(length=36), nullable=True),
    sa.Column('launched_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('scored_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('debrief_viewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('launch_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempt_group_id', sa.String(length=36), nullable=True),
    sa.Column('attempt_index', sa.Integer(), nullable=True),
    sa.Column('attempt_role', sa.String(length=32), server_default='single', nullable=False),
    sa.Column('source_session_id', sa.String(length=36), nullable=True),
    sa.Column('source_pack_variant', sa.String(length=64), nullable=True),
    sa.Column('feedback_condition', sa.String(length=32), nullable=True),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by_user_id', sa.String(length=100), nullable=True),
    sa.Column('revoke_reason', sa.Text(), nullable=True),
    sa.Column('task_family_id', sa.String(length=36), nullable=False),
    sa.Column('is_preview', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'run_id'], ['assessment_runs.tenant_id', 'assessment_runs.id'], name='fk_assessment_participants_run_tenant'),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_assessment_participants_session_tenant'),
    sa.ForeignKeyConstraint(['tenant_id', 'task_family_id'], ['task_families.tenant_id', 'task_families.id'], name='fk_assessment_participants_task_family_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_assessment_participants_tenant_id_id')
    )

    op.create_index('ix_assessment_participants_launch_token_hash', 'assessment_participants', ['launch_token_hash'], unique=True)

    op.create_index('ix_assessment_participants_participant_email', 'assessment_participants', ['participant_email'], unique=False)

    op.create_index('ix_assessment_participants_run_id', 'assessment_participants', ['run_id'], unique=False)

    op.create_index('ix_assessment_participants_session_id', 'assessment_participants', ['session_id'], unique=True)

    op.create_index('ix_assessment_participants_task_family_id', 'assessment_participants', ['task_family_id'], unique=False)

    op.create_index('ix_assessment_participants_tenant_id', 'assessment_participants', ['tenant_id'], unique=False)

    op.create_index('ix_assessment_participants_tenant_run', 'assessment_participants', ['tenant_id', 'run_id'], unique=False)

    op.create_index('ix_assessment_participants_tenant_session', 'assessment_participants', ['tenant_id', 'session_id'], unique=False)

    op.create_index('ix_assessment_participants_tenant_task_family', 'assessment_participants', ['tenant_id', 'task_family_id'], unique=False)

    op.create_table('assistant_feedback',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('candidate_id', sa.String(length=100), nullable=False),
    sa.Column('helpful', sa.Boolean(), nullable=False),
    sa.Column('confusion_tags', sa.JSON(), nullable=False),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_assistant_feedback_session_tenant'),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_assistant_feedback_candidate_id', 'assistant_feedback', ['candidate_id'], unique=False)

    op.create_index('ix_assistant_feedback_session_id', 'assistant_feedback', ['session_id'], unique=False)

    op.create_index('ix_assistant_feedback_tenant_id', 'assistant_feedback', ['tenant_id'], unique=False)

    op.create_index('ix_assistant_feedback_tenant_session', 'assistant_feedback', ['tenant_id', 'session_id'], unique=False)

    op.create_table('candidate_workspace_artifacts',
    sa.Column('artifact_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('artifact_type', sa.String(length=64), nullable=False),
    sa.Column('title', sa.String(length=255), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('latest_revision_id', sa.String(length=36), nullable=True),
    sa.Column('created_by_actor', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_candidate_workspace_artifacts_session_tenant'),
    sa.PrimaryKeyConstraint('artifact_id'),
    sa.UniqueConstraint('tenant_id', 'artifact_id', name='uq_candidate_workspace_artifacts_tenant_artifact')
    )

    op.create_index('ix_candidate_workspace_artifacts_session', 'candidate_workspace_artifacts', ['tenant_id', 'session_id'], unique=False)

    op.create_table('candidate_workspace_change_sets',
    sa.Column('changeset_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('summary', sa.Text(), nullable=False),
    sa.Column('rationale', sa.Text(), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('operations', sa.JSON(), nullable=False),
    sa.Column('created_by_actor', sa.String(length=32), nullable=False),
    sa.Column('supersedes_changeset_id', sa.String(length=36), nullable=True),
    sa.Column('apply_error_code', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('applied_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_candidate_workspace_change_sets_session_tenant'),
    sa.PrimaryKeyConstraint('changeset_id')
    )

    op.create_index('ix_candidate_workspace_change_sets_session_status', 'candidate_workspace_change_sets', ['tenant_id', 'session_id', 'status'], unique=False)

    op.create_table('candidate_workspace_messages',
    sa.Column('message_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('role', sa.String(length=16), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('metadata', sa.JSON(), nullable=False),
    sa.Column('seq', sa.Integer(), nullable=False),
    sa.Column('created_by_actor', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_candidate_workspace_messages_session_tenant'),
    sa.PrimaryKeyConstraint('message_id'),
    sa.UniqueConstraint('tenant_id', 'session_id', 'message_id', name='uq_candidate_workspace_messages_tenant_session_id')
    )

    op.create_index('ix_candidate_workspace_messages_session_seq', 'candidate_workspace_messages', ['tenant_id', 'session_id', 'seq'], unique=True)

    op.create_table('candidate_workspace_staged_outputs',
    sa.Column('staged_output_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('output_type', sa.String(length=64), nullable=False),
    sa.Column('content', sa.JSON(), nullable=True),
    sa.Column('metadata', sa.JSON(), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('created_by_actor', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_candidate_workspace_staged_outputs_session_tenant'),
    sa.PrimaryKeyConstraint('staged_output_id')
    )

    op.create_index('ix_candidate_workspace_staged_outputs_session', 'candidate_workspace_staged_outputs', ['tenant_id', 'session_id'], unique=False)

    op.create_table('candidate_workspace_tool_invocations',
    sa.Column('invocation_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('assistant_turn_id', sa.String(length=36), nullable=False),
    sa.Column('request_message_id', sa.String(length=36), nullable=False),
    sa.Column('step_index', sa.Integer(), nullable=False),
    sa.Column('provider_tool_call_id', sa.Text(), nullable=False),
    sa.Column('tool_name', sa.String(length=64), nullable=False),
    sa.Column('arguments', sa.JSON(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('result', sa.JSON(), nullable=True),
    sa.Column('result_sha256', sa.String(length=64), nullable=True),
    sa.Column('error_code', sa.String(length=128), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("(status = 'requested' AND result IS NULL AND result_sha256 IS NULL AND error_code IS NULL AND completed_at IS NULL) OR (status = 'completed' AND result IS NOT NULL AND result_sha256 IS NOT NULL AND length(result_sha256) = 64 AND error_code IS NULL AND completed_at IS NOT NULL) OR (status = 'failed' AND result IS NULL AND result_sha256 IS NULL AND error_code IS NOT NULL AND completed_at IS NOT NULL)", name='ck_workspace_tool_invocations_state'),
    sa.CheckConstraint("status IN ('requested', 'completed', 'failed')", name='ck_workspace_tool_invocations_status'),
    sa.CheckConstraint('step_index >= 0', name='ck_workspace_tool_invocations_step_index'),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_workspace_tool_invocations_session_tenant'),
    sa.PrimaryKeyConstraint('invocation_id'),
    sa.UniqueConstraint('tenant_id', 'assistant_turn_id', 'step_index', name='uq_workspace_tool_invocations_turn_step')
    )

    op.create_index('ix_workspace_tool_invocations_session_turn', 'candidate_workspace_tool_invocations', ['tenant_id', 'session_id', 'assistant_turn_id', 'step_index'], unique=False)

    op.create_table('context_injection_traces',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('agent_type', sa.String(length=64), nullable=False),
    sa.Column('actor_role', sa.String(length=64), nullable=False),
    sa.Column('mode', sa.String(length=32), nullable=False),
    sa.Column('context_keys', sa.JSON(), nullable=False),
    sa.Column('precedence_order', sa.JSON(), nullable=False),
    sa.Column('policy_version', sa.String(length=32), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('memory_entry_ids', sa.JSON(), server_default='[]', nullable=False),
    sa.Column('chunk_ids', sa.JSON(), server_default='[]', nullable=False),
    sa.Column('ranking_features', sa.JSON(), server_default='{}', nullable=False),
    sa.Column('query_text', sa.Text(), nullable=True),
    sa.Column('token_budget', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_context_injection_traces_session_tenant'),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_context_injection_traces_session_id', 'context_injection_traces', ['session_id'], unique=False)

    op.create_index('ix_context_injection_traces_tenant_id', 'context_injection_traces', ['tenant_id'], unique=False)

    op.create_index('ix_context_injection_traces_tenant_session', 'context_injection_traces', ['tenant_id', 'session_id'], unique=False)

    op.create_table('deliverables',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('part_id', sa.String(length=36), nullable=True),
    sa.Column('content_markdown', sa.Text(), nullable=False),
    sa.Column('embedded_artifacts', sa.JSON(), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('deliverable_type', sa.String(length=64), nullable=False),
    sa.Column('content_json', sa.JSON(), nullable=False),
    sa.Column('artifact_manifest', sa.JSON(), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('raw_content_retained', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_deliverables_session_tenant'),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_deliverables_session_id', 'deliverables', ['session_id'], unique=False)

    op.create_index('ix_deliverables_tenant_id', 'deliverables', ['tenant_id'], unique=False)

    op.create_table('employer_session_views',
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('projection_version', sa.String(length=32), nullable=False),
    sa.Column('stream_position', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_employer_session_views_session_tenant'),
    sa.PrimaryKeyConstraint('session_id')
    )

    op.create_index('ix_employer_session_views_tenant_id', 'employer_session_views', ['tenant_id'], unique=False)

    op.create_table('event_logs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('event_type', sa.String(length=64), nullable=False),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('stream_position', sa.Integer(), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('schema_version', sa.String(length=16), nullable=False),
    sa.Column('event_schema_version', sa.String(length=16), server_default='0.3.0', nullable=False),
    sa.Column('actor', sa.String(length=16), nullable=False),
    sa.Column('producer', sa.String(length=64), server_default='legacy_unknown', nullable=False),
    sa.Column('trust_class', sa.String(length=32), server_default='legacy_unknown', nullable=False),
    sa.Column('producer_event_id', sa.String(length=128), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_event_logs_session_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'session_id', 'producer_event_id', name='uq_event_logs_tenant_session_producer_event'),
    sa.UniqueConstraint('tenant_id', 'session_id', 'stream_position', name='uq_event_logs_tenant_session_position')
    )

    op.create_index('ix_event_logs_event_type', 'event_logs', ['event_type'], unique=False)

    op.create_index('ix_event_logs_session_id', 'event_logs', ['session_id'], unique=False)

    op.create_index('ix_event_logs_tenant_id', 'event_logs', ['tenant_id'], unique=False)

    op.create_table('evidence_packets',
    sa.Column('packet_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('schema_version', sa.String(length=32), nullable=False),
    sa.Column('continuity_ids', sa.JSON(), nullable=False),
    sa.Column('packet', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_evidence_packets_session_tenant'),
    sa.PrimaryKeyConstraint('packet_id')
    )

    op.create_index('ix_evidence_packets_session_id', 'evidence_packets', ['session_id'], unique=False)

    op.create_index('ix_evidence_packets_tenant_id', 'evidence_packets', ['tenant_id'], unique=False)

    op.create_index('ix_evidence_packets_tenant_session', 'evidence_packets', ['tenant_id', 'session_id'], unique=False)

    op.create_table('export_runs',
    sa.Column('run_id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_export_runs_session_tenant'),
    sa.PrimaryKeyConstraint('run_id')
    )

    op.create_index('ix_export_runs_session_id', 'export_runs', ['session_id'], unique=False)

    op.create_index('ix_export_runs_tenant_id', 'export_runs', ['tenant_id'], unique=False)

    op.create_table('human_reviews',
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('notes_markdown', sa.Text(), nullable=True),
    sa.Column('tags', sa.JSON(), nullable=False),
    sa.Column('override_overall_score', sa.Float(), nullable=True),
    sa.Column('dimension_overrides', sa.JSON(), nullable=False),
    sa.Column('reviewer_id', sa.String(length=100), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tool_version_at_decision', sa.String(length=64), nullable=True),
    sa.Column('notice_delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('review_status', sa.String(length=24), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_human_reviews_session_tenant'),
    sa.PrimaryKeyConstraint('session_id')
    )

    op.create_index('ix_human_reviews_tenant_id', 'human_reviews', ['tenant_id'], unique=False)

    op.create_index('ix_human_reviews_tenant_session', 'human_reviews', ['tenant_id', 'session_id'], unique=False)

    op.create_table('interpretation_views',
    sa.Column('view_id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('projection_version', sa.String(length=32), nullable=True),
    sa.Column('stream_position', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_interpretation_views_session_tenant'),
    sa.PrimaryKeyConstraint('view_id')
    )

    op.create_index('ix_interpretation_views_session_id', 'interpretation_views', ['session_id'], unique=False)

    op.create_index('ix_interpretation_views_tenant_id', 'interpretation_views', ['tenant_id'], unique=False)

    op.create_index('ix_interpretation_views_tenant_session', 'interpretation_views', ['tenant_id', 'session_id'], unique=False)

    op.create_table('workspace_dictation_recordings',
    sa.Column('receipt_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('mime_type', sa.String(length=128), nullable=False),
    sa.Column('duration_ms', sa.Integer(), nullable=False),
    sa.Column('size_bytes', sa.Integer(), nullable=False),
    sa.Column('audio_sha256', sa.String(length=64), nullable=False),
    sa.Column('transcript_text', sa.Text(), nullable=True),
    sa.Column('transcript_sha256', sa.String(length=64), nullable=True),
    sa.Column('provider', sa.String(length=64), nullable=False),
    sa.Column('model', sa.String(length=128), nullable=False),
    sa.Column('provider_request_id', sa.String(length=128), nullable=True),
    sa.Column('error_code', sa.String(length=64), nullable=True),
    sa.Column('audio_retained', sa.Boolean(), nullable=False),
    sa.Column('audio_bytes', sa.LargeBinary(), nullable=True),
    sa.Column('raw_content_purged_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("length(audio_sha256) = 64 AND (transcript_sha256 IS NULL OR length(transcript_sha256) = 64)", name='ck_workspace_dictation_recordings_hashes'),
    sa.CheckConstraint('duration_ms > 0 AND size_bytes > 0', name='ck_workspace_dictation_recordings_positive_media'),
    sa.CheckConstraint("(audio_retained = true AND audio_bytes IS NOT NULL AND raw_content_purged_at IS NULL) OR (audio_retained = false AND audio_bytes IS NULL)", name='ck_workspace_dictation_recordings_retention'),
    sa.CheckConstraint("status IN ('uploaded', 'transcribed', 'failed')", name='ck_workspace_dictation_recordings_status'),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_workspace_dictation_recordings_session_tenant', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('receipt_id')
    )

    op.create_index('ix_workspace_dictation_recordings_session_id', 'workspace_dictation_recordings', ['session_id'], unique=False)

    op.create_index('ix_workspace_dictation_recordings_status', 'workspace_dictation_recordings', ['status'], unique=False)

    op.create_index('ix_workspace_dictation_recordings_tenant_id', 'workspace_dictation_recordings', ['tenant_id'], unique=False)

    op.create_table('oral_responses',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('question_id', sa.String(length=128), nullable=True),
    sa.Column('clip_type', sa.String(length=64), nullable=False),
    sa.Column('duration_ms', sa.Integer(), server_default='0', nullable=False),
    sa.Column('mime_type', sa.String(length=128), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('transcript_text', sa.Text(), nullable=False),
    sa.Column('transcription_model', sa.String(length=128), nullable=False),
    sa.Column('request_id', sa.String(length=64), nullable=True),
    sa.Column('audio_retained', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('audio_blob_b64', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_oral_responses_session_tenant'),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_oral_responses_clip_type', 'oral_responses', ['clip_type'], unique=False)

    op.create_index('ix_oral_responses_session_id', 'oral_responses', ['session_id'], unique=False)

    op.create_index('ix_oral_responses_status', 'oral_responses', ['status'], unique=False)

    op.create_index('ix_oral_responses_tenant_id', 'oral_responses', ['tenant_id'], unique=False)

    op.create_table('reports',
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('projection_version', sa.String(length=32), nullable=True),
    sa.Column('stream_position', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_reports_session_tenant'),
    sa.PrimaryKeyConstraint('session_id')
    )

    op.create_index('ix_reports_tenant_id', 'reports', ['tenant_id'], unique=False)

    op.create_table('review_queue',
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('reason', sa.String(length=255), nullable=False),
    sa.Column('created_by', sa.String(length=100), nullable=False),
    sa.Column('reviewer_note', sa.Text(), nullable=True),
    sa.Column('resolution', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_review_queue_session_tenant'),
    sa.PrimaryKeyConstraint('session_id')
    )

    op.create_index('ix_review_queue_status', 'review_queue', ['status'], unique=False)

    op.create_index('ix_review_queue_tenant_id', 'review_queue', ['tenant_id'], unique=False)

    op.create_index('ix_review_queue_tenant_session', 'review_queue', ['tenant_id', 'session_id'], unique=False)

    op.create_table('score_runs',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('scorer_version', sa.String(length=32), nullable=False),
    sa.Column('rubric_record_id', sa.String(length=36), nullable=False),
    sa.Column('rubric_version', sa.String(length=32), nullable=False),
    sa.Column('rubric_owner_tenant_id', sa.String(length=100), nullable=True),
    sa.Column('status', sa.String(length=32), server_default='completed', nullable=False),
    sa.Column('is_current', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('assessment_template_id', sa.String(length=128), nullable=True),
    sa.Column('input_stream_position', sa.Integer(), nullable=True),
    sa.Column('model_id_served', sa.String(length=128), nullable=True),
    sa.Column('mode', sa.String(length=16), server_default='live', nullable=True),
    sa.Column('reviewer_key_present', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('job_id', sa.String(length=36), nullable=True),
    sa.Column('job_attempt', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_score_runs_session_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_score_runs_tenant_id'),
    sa.UniqueConstraint('tenant_id', 'job_id', 'job_attempt', name='uq_score_runs_job_attempt')
    )

    op.create_index('ix_score_runs_job_id', 'score_runs', ['job_id'], unique=False)

    op.create_index('ix_score_runs_session_id', 'score_runs', ['session_id'], unique=False)

    op.create_index('ix_score_runs_tenant_id', 'score_runs', ['tenant_id'], unique=False)

    op.create_index('ix_score_runs_tenant_session', 'score_runs', ['tenant_id', 'session_id'], unique=False)

    op.create_index('uq_score_runs_current_per_session', 'score_runs', ['tenant_id', 'session_id'], unique=True, postgresql_where=sa.text('is_current = true'))

    op.create_table('session_memory_digests',
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('summary_text', sa.Text(), nullable=False),
    sa.Column('facts_json', sa.JSON(), nullable=False),
    sa.Column('risk_signals', sa.JSON(), nullable=False),
    sa.Column('open_questions', sa.JSON(), nullable=False),
    sa.Column('last_event_offset', sa.Integer(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_session_memory_digests_session_tenant'),
    sa.PrimaryKeyConstraint('session_id')
    )

    op.create_index('ix_session_memory_digests_tenant_id', 'session_memory_digests', ['tenant_id'], unique=False)

    op.create_index('ix_session_memory_digests_tenant_session', 'session_memory_digests', ['tenant_id', 'session_id'], unique=False)

    op.create_table('submission_reviews',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('reviewer_id', sa.String(length=100), nullable=False),
    sa.Column('review_mode', sa.String(length=32), nullable=False),
    sa.Column('decision', sa.String(length=32), nullable=True),
    sa.Column('reviewer_note', sa.Text(), nullable=True),
    sa.Column('blindness_receipt', sa.JSON(), nullable=True),
    sa.Column('dimension_scores', sa.JSON(), nullable=False),
    sa.Column('composite_score', sa.Float(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_submission_reviews_session_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_submission_reviews_tenant_id_id'),
    sa.UniqueConstraint('tenant_id', 'session_id', 'reviewer_id', name='uq_submission_reviews_tenant_session_reviewer')
    )

    op.create_index('ix_submission_reviews_reviewer_id', 'submission_reviews', ['reviewer_id'], unique=False)

    op.create_index('ix_submission_reviews_session_id', 'submission_reviews', ['session_id'], unique=False)

    op.create_index('ix_submission_reviews_tenant_id', 'submission_reviews', ['tenant_id'], unique=False)

    op.create_index('ix_submission_reviews_tenant_reviewer', 'submission_reviews', ['tenant_id', 'reviewer_id'], unique=False)

    op.create_index('ix_submission_reviews_tenant_session', 'submission_reviews', ['tenant_id', 'session_id'], unique=False)

    op.create_table('calibration_scores',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('cohort_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('review_id', sa.String(length=36), nullable=False),
    sa.Column('reviewer_id', sa.String(length=100), nullable=False),
    sa.Column('review_mode', sa.String(length=32), nullable=False),
    sa.Column('blindness_receipt', sa.JSON(), nullable=True),
    sa.Column('composite_score', sa.Float(), nullable=False),
    sa.Column('dimension_scores', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'cohort_id'], ['calibration_cohorts.tenant_id', 'calibration_cohorts.cohort_id'], name='fk_calibration_scores_cohort_tenant'),
    sa.ForeignKeyConstraint(['tenant_id', 'review_id'], ['submission_reviews.tenant_id', 'submission_reviews.id'], name='fk_calibration_scores_review_tenant'),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_calibration_scores_session_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'review_id', name='uq_calibration_scores_tenant_review')
    )

    op.create_index('ix_calibration_scores_cohort_id', 'calibration_scores', ['cohort_id'], unique=False)

    op.create_index('ix_calibration_scores_review_id', 'calibration_scores', ['review_id'], unique=False)

    op.create_index('ix_calibration_scores_reviewer_id', 'calibration_scores', ['reviewer_id'], unique=False)

    op.create_index('ix_calibration_scores_session_id', 'calibration_scores', ['session_id'], unique=False)

    op.create_index('ix_calibration_scores_tenant_cohort', 'calibration_scores', ['tenant_id', 'cohort_id'], unique=False)

    op.create_index('ix_calibration_scores_tenant_id', 'calibration_scores', ['tenant_id'], unique=False)

    op.create_index('ix_calibration_scores_tenant_session', 'calibration_scores', ['tenant_id', 'session_id'], unique=False)

    op.create_table('calibration_adjudications',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('adjudicator_id', sa.String(length=100), nullable=False),
    sa.Column('classification', sa.String(length=64), nullable=False),
    sa.Column('dimension_scores', sa.JSON(), nullable=False),
    sa.Column('adjudicator_note', sa.Text(), nullable=False),
    sa.Column('blind_review_ids', sa.JSON(), nullable=False),
    sa.Column('instrument_hash', sa.String(length=64), nullable=False),
    sa.Column('rubric_version', sa.String(length=64), nullable=False),
    sa.Column('model_id', sa.String(length=255), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_calibration_adjudications_session_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'session_id', name='uq_calibration_adjudications_tenant_session')
    )

    op.create_index('ix_calibration_adjudications_adjudicator_id', 'calibration_adjudications', ['adjudicator_id'], unique=False)

    op.create_index('ix_calibration_adjudications_session_id', 'calibration_adjudications', ['session_id'], unique=False)

    op.create_index('ix_calibration_adjudications_tenant_id', 'calibration_adjudications', ['tenant_id'], unique=False)

    op.create_index('ix_calibration_adjudications_tenant_session', 'calibration_adjudications', ['tenant_id', 'session_id'], unique=False)

    op.create_table('candidate_workspace_artifact_revisions',
    sa.Column('revision_id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('artifact_id', sa.String(length=36), nullable=False),
    sa.Column('parent_revision_id', sa.String(length=36), nullable=True),
    sa.Column('revision_number', sa.Integer(), nullable=False),
    sa.Column('content', sa.JSON(), nullable=True),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('metadata', sa.JSON(), nullable=False),
    sa.Column('created_by_actor', sa.String(length=32), nullable=False),
    sa.Column('created_by_subject', sa.String(length=255), nullable=True),
    sa.Column('creation_reason', sa.String(length=32), nullable=False),
    sa.Column('created_from_changeset_id', sa.String(length=36), nullable=True),
    sa.Column('client_save_id', sa.String(length=36), nullable=True),
    sa.Column('content_purged_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("created_by_actor IN ('candidate', 'assistant', 'system')", name='ck_candidate_workspace_revision_actor'),
    sa.CheckConstraint("creation_reason IN ('candidate_save', 'changeset_apply', 'system_seed', 'import')", name='ck_candidate_workspace_revision_creation_reason'),
    sa.CheckConstraint("(creation_reason = 'candidate_save' AND created_by_actor = 'candidate' AND created_by_subject IS NOT NULL AND client_save_id IS NOT NULL AND created_from_changeset_id IS NULL) OR (creation_reason = 'changeset_apply' AND created_by_actor = 'assistant' AND created_by_subject IS NULL AND client_save_id IS NULL AND created_from_changeset_id IS NOT NULL) OR (creation_reason IN ('system_seed', 'import') AND created_by_subject IS NULL AND client_save_id IS NULL AND created_from_changeset_id IS NULL)", name='ck_candidate_workspace_revision_attribution'),
    sa.ForeignKeyConstraint(['tenant_id', 'artifact_id'], ['candidate_workspace_artifacts.tenant_id', 'candidate_workspace_artifacts.artifact_id'], name='fk_candidate_workspace_revisions_artifact'),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id', 'artifact_id', 'parent_revision_id'], ['candidate_workspace_artifact_revisions.tenant_id', 'candidate_workspace_artifact_revisions.session_id', 'candidate_workspace_artifact_revisions.artifact_id', 'candidate_workspace_artifact_revisions.revision_id'], name='fk_candidate_workspace_revision_parent'),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_candidate_workspace_revisions_session_tenant'),
    sa.PrimaryKeyConstraint('revision_id'),
    sa.UniqueConstraint('tenant_id', 'session_id', 'client_save_id', name='uq_candidate_workspace_revision_client_save'),
    sa.UniqueConstraint('tenant_id', 'artifact_id', 'revision_number', name='uq_candidate_workspace_revision_number'),
    sa.UniqueConstraint('tenant_id', 'session_id', 'artifact_id', 'revision_id', name='uq_candidate_workspace_revision_lineage')
    )

    op.create_index('ix_candidate_workspace_revisions_artifact', 'candidate_workspace_artifact_revisions', ['artifact_id', 'revision_number'], unique=False)

    op.create_index('ix_candidate_workspace_revisions_session', 'candidate_workspace_artifact_revisions', ['tenant_id', 'session_id'], unique=False)

    op.create_table('candidate_workspace_context_items',
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('context_item_id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('created_by_subject', sa.String(length=255), nullable=False),
    sa.Column('source_kind', sa.String(length=32), nullable=False),
    sa.Column('source_id', sa.String(length=100), nullable=False),
    sa.Column('source_revision_id', sa.String(length=36), nullable=True),
    sa.Column('source_content_hash', sa.String(length=64), nullable=False),
    sa.Column('segments', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('removed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('consumed_by_request_message_id', sa.String(length=36), nullable=True),
    sa.CheckConstraint("source_kind IN ('artifact_revision', 'assistant_message')", name='ck_workspace_context_items_source_kind'),
    sa.CheckConstraint("(source_kind = 'artifact_revision' AND source_revision_id IS NOT NULL) OR (source_kind = 'assistant_message' AND source_revision_id IS NULL)", name='ck_workspace_context_items_revision_shape'),
    sa.CheckConstraint("NOT (removed_at IS NOT NULL AND consumed_by_request_message_id IS NOT NULL)", name='ck_workspace_context_items_terminal_state'),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id', 'consumed_by_request_message_id'], ['candidate_workspace_messages.tenant_id', 'candidate_workspace_messages.session_id', 'candidate_workspace_messages.message_id'], name='fk_workspace_context_items_consumed_message'),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_workspace_context_items_session_tenant'),
    sa.PrimaryKeyConstraint('tenant_id', 'context_item_id')
    )

    op.create_index('ix_workspace_context_items_session_pending', 'candidate_workspace_context_items', ['tenant_id', 'session_id', 'created_at'], unique=False)

    op.create_table('email_deliveries',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('assessment_participant_id', sa.String(length=36), nullable=True),
    sa.Column('org_invite_id', sa.String(length=36), nullable=True),
    sa.Column('recipient_email', sa.String(length=255), nullable=False),
    sa.Column('subject', sa.Text(), nullable=True),
    sa.Column('html_body', sa.Text(), nullable=True),
    sa.Column('text_body', sa.Text(), nullable=True),
    sa.Column('status', sa.String(length=32), nullable=False),
    sa.Column('provider_message_id', sa.String(length=128), nullable=True),
    sa.Column('idempotency_key', sa.String(length=255), nullable=False),
    sa.Column('job_id', sa.String(length=36), nullable=True),
    sa.Column('reserved_token_hash', sa.String(length=64), nullable=False),
    sa.Column('reserved_token_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempts', sa.Integer(), nullable=False),
    sa.Column('last_error_class', sa.String(length=64), nullable=True),
    sa.Column('last_error_detail', sa.Text(), nullable=True),
    sa.Column('queued_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('sent_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("(kind = 'assessment_invite' AND assessment_participant_id IS NOT NULL AND org_invite_id IS NULL) OR (kind = 'org_invite' AND org_invite_id IS NOT NULL AND assessment_participant_id IS NULL)", name='ck_email_deliveries_target'),
    sa.CheckConstraint("kind IN ('assessment_invite', 'org_invite')", name='ck_email_deliveries_kind'),
    sa.CheckConstraint("status IN ('queued', 'sent', 'delivered', 'delivery_delayed', 'bounced', 'failed', 'suppressed', 'opened', 'complained')", name='ck_email_deliveries_status'),
    sa.ForeignKeyConstraint(['tenant_id', 'assessment_participant_id'], ['assessment_participants.tenant_id', 'assessment_participants.id'], name='fk_email_deliveries_assessment_participant_tenant'),
    sa.ForeignKeyConstraint(['tenant_id', 'job_id'], ['job_runs.tenant_id', 'job_runs.id'], name='fk_email_deliveries_job_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('idempotency_key', name='uq_email_deliveries_idempotency_key'),
    sa.UniqueConstraint('job_id', name='uq_email_deliveries_job_id'),
    sa.UniqueConstraint('provider_message_id', name='uq_email_deliveries_provider_message_id'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_email_deliveries_tenant_id_id')
    )

    op.create_index('ix_email_deliveries_status', 'email_deliveries', ['status'], unique=False)

    op.create_index('ix_email_deliveries_tenant_assessment_participant', 'email_deliveries', ['tenant_id', 'assessment_participant_id'], unique=False)

    op.create_index('ix_email_deliveries_tenant_id', 'email_deliveries', ['tenant_id'], unique=False)

    op.create_index('ix_email_deliveries_tenant_org_invite', 'email_deliveries', ['tenant_id', 'org_invite_id'], unique=False)

    op.create_index('ix_email_deliveries_tenant_status', 'email_deliveries', ['tenant_id', 'status'], unique=False)

    op.create_table('llm_call_records',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('agent_type', sa.String(length=32), nullable=False),
    sa.Column('provider', sa.String(length=64), nullable=False),
    sa.Column('model_id_called', sa.String(length=128), nullable=False),
    sa.Column('model_id_served', sa.String(length=128), nullable=False),
    sa.Column('purpose', sa.String(length=128), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=True),
    sa.Column('job_id', sa.String(length=36), nullable=True),
    sa.Column('case_id', sa.String(length=36), nullable=True),
    sa.Column('case_version', sa.String(length=32), nullable=True),
    sa.Column('rubric_version', sa.String(length=32), nullable=True),
    sa.Column('scorer_version', sa.String(length=32), nullable=True),
    sa.Column('prompt_pack_version', sa.String(length=32), nullable=True),
    sa.Column('raw_response_body', sa.Text(), nullable=False),
    sa.Column('finish_reason', sa.String(length=64), nullable=True),
    sa.Column('latency_ms', sa.Integer(), nullable=False),
    sa.Column('prompt_tokens', sa.Integer(), nullable=True),
    sa.Column('completion_tokens', sa.Integer(), nullable=True),
    sa.Column('total_tokens', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('raw_body_purged_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('request_fingerprint', sa.String(length=64), nullable=False),
    sa.Column('request_params', sa.JSON(), nullable=False),
    sa.Column('score_run_id', sa.String(length=36), nullable=True),
    sa.Column('dimension', sa.String(length=128), nullable=True),
    sa.Column('call_ordinal', sa.Integer(), nullable=True),
    sa.Column('cost_usd', sa.Numeric(precision=20, scale=10), nullable=True),
    sa.Column('cost_source', sa.String(length=32), nullable=True),
    sa.Column('priced_model_id', sa.String(length=128), nullable=True),
    sa.Column('pricing_catalog_version', sa.String(length=64), nullable=True),
    sa.CheckConstraint("cost_source IN ('provider_reported', 'litellm_calculated', 'unpriced')", name='ck_llm_call_records_cost_source'),
    sa.CheckConstraint('cost_usd >= 0', name='ck_llm_call_records_cost_usd_nonnegative'),
    sa.ForeignKeyConstraint(['tenant_id', 'score_run_id'], ['score_runs.tenant_id', 'score_runs.id'], name='fk_llm_call_records_score_run_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('tenant_id', 'score_run_id', 'call_ordinal', name='uq_llm_call_records_run_ordinal')
    )

    op.create_index('ix_llm_call_records_agent_type', 'llm_call_records', ['agent_type'], unique=False)

    op.create_index('ix_llm_call_records_case_id', 'llm_call_records', ['case_id'], unique=False)

    op.create_index('ix_llm_call_records_job_id', 'llm_call_records', ['job_id'], unique=False)


    op.create_index('ix_llm_call_records_replay_key', 'llm_call_records', ['tenant_id', 'score_run_id', 'request_fingerprint'], unique=False)

    op.create_index('ix_llm_call_records_score_run_id', 'llm_call_records', ['score_run_id'], unique=False)

    op.create_index('ix_llm_call_records_session_id', 'llm_call_records', ['session_id'], unique=False)

    op.create_index('ix_llm_call_records_tenant_case', 'llm_call_records', ['tenant_id', 'case_id'], unique=False)

    op.create_index('ix_llm_call_records_tenant_id', 'llm_call_records', ['tenant_id'], unique=False)

    op.create_index('ix_llm_call_records_tenant_job', 'llm_call_records', ['tenant_id', 'job_id'], unique=False)

    op.create_index('ix_llm_call_records_tenant_session_agent', 'llm_call_records', ['tenant_id', 'session_id', 'agent_type'], unique=False)

    op.create_table('session_segments',
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('message_id', sa.String(length=100), nullable=False),
    sa.Column('segment_index', sa.Integer(), nullable=False),
    sa.Column('classifier_version', sa.String(length=100), nullable=False),
    sa.Column('span_text', sa.Text(), nullable=False),
    sa.Column('span_start', sa.Integer(), nullable=False),
    sa.Column('span_end', sa.Integer(), nullable=False),
    sa.Column('function', sa.String(length=16), nullable=False),
    sa.Column('attributes', sa.JSON(), nullable=False),
    sa.Column('depends_on', sa.Integer(), nullable=True),
    sa.Column('support_verdict', sa.String(length=16), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_session_segments_session_tenant'),
    sa.PrimaryKeyConstraint('tenant_id', 'session_id', 'message_id', 'segment_index')
    )
    op.create_index('ix_session_segments_tenant_id', 'session_segments', ['tenant_id'], unique=False)
    op.create_table('session_classified_actions',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('classifier_version', sa.String(length=100), nullable=False),
    sa.Column('covered_from_position', sa.Integer(), nullable=False),
    sa.Column('covered_to_position', sa.Integer(), nullable=False),
    sa.Column('request_message_id', sa.String(length=100), nullable=True),
    sa.Column('entry', sa.JSON(), nullable=False),
    sa.Column('rejection_reasons', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_session_classified_actions_session_tenant'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_session_classified_actions_tenant_id', 'session_classified_actions', ['tenant_id'], unique=False)
    op.create_index('ix_session_classified_actions_session_version', 'session_classified_actions', ['tenant_id', 'session_id', 'classifier_version'], unique=False)
    op.create_table('score_results',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('session_id', sa.String(length=36), nullable=False),
    sa.Column('objective_metrics', sa.JSON(), nullable=False),
    sa.Column('dimension_scores', sa.JSON(), nullable=False),
    sa.Column('confidence', sa.Float(), nullable=False),
    sa.Column('needs_human_review', sa.Boolean(), nullable=False),
    sa.Column('scorer_version', sa.String(length=32), nullable=False),
    sa.Column('rubric_version', sa.String(length=32), nullable=False),
    sa.Column('task_family_version', sa.String(length=32), nullable=False),
    sa.Column('model_id', sa.String(length=128), nullable=False),
    sa.Column('trigger_codes', sa.JSON(), nullable=False),
    sa.Column('trigger_impacts', sa.JSON(), nullable=False),
    sa.Column('scored_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('llm_traces', sa.JSON(), nullable=False),
    sa.Column('dimension_evidence', sa.JSON(), nullable=False),
    sa.Column('overall_score', sa.Float(), nullable=True),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('tool_version_at_decision', sa.String(length=64), nullable=True),
    sa.Column('notice_delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('evaluator_conformance', sa.JSON(), server_default='{}', nullable=False),
    sa.Column('trigger_evidence', sa.JSON(), server_default='{}', nullable=False),
    sa.Column('score_run_id', sa.String(length=36), nullable=False),
    sa.Column('scoring_protocol', sa.String(length=16), server_default='legacy', nullable=False),
    sa.Column('session_record', sa.JSON(), nullable=True),
    sa.Column('adaptive_feedback_pair', sa.JSON(), nullable=True),
    sa.Column('guidance_uptake', sa.JSON(), nullable=True),
    sa.Column('classified_turns_reused', sa.Integer(), server_default='0', nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'score_run_id'], ['score_runs.tenant_id', 'score_runs.id'], name='fk_score_results_score_run_tenant'),
    sa.ForeignKeyConstraint(['tenant_id', 'session_id'], ['sessions.tenant_id', 'sessions.id'], name='fk_score_results_session_tenant'),
    sa.PrimaryKeyConstraint('id')
    )

    op.create_index('ix_score_results_score_run_id', 'score_results', ['score_run_id'], unique=False)

    op.create_index('ix_score_results_session_id', 'score_results', ['session_id'], unique=False)

    op.create_index('ix_score_results_tenant_id', 'score_results', ['tenant_id'], unique=False)

    op.create_table('email_delivery_events',
    sa.Column('id', sa.String(length=36), nullable=False),
    sa.Column('tenant_id', sa.String(length=100), nullable=False),
    sa.Column('delivery_id', sa.String(length=36), nullable=False),
    sa.Column('event_type', sa.String(length=64), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('svix_id', sa.String(length=255), nullable=False),
    sa.Column('payload', sa.JSON(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'delivery_id'], ['email_deliveries.tenant_id', 'email_deliveries.id'], name='fk_email_delivery_events_delivery_tenant'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('svix_id', name='uq_email_delivery_events_svix_id')
    )

    op.create_index('ix_email_delivery_events_delivery_id', 'email_delivery_events', ['delivery_id'], unique=False)

    op.create_index('ix_email_delivery_events_tenant_delivery_occurred', 'email_delivery_events', ['tenant_id', 'delivery_id', 'occurred_at'], unique=False)

    op.create_index('ix_email_delivery_events_tenant_id', 'email_delivery_events', ['tenant_id'], unique=False)

    op.create_table(
        "feedback_chat_messages",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(100), nullable=False),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("llm_call_id", sa.String(36), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "session_id"], ["sessions.tenant_id", "sessions.id"], name="fk_feedback_chat_session_tenant"),
        sa.CheckConstraint("role IN ('candidate', 'coach')", name="ck_feedback_chat_role"),
        sa.CheckConstraint("status IN ('pending', 'delivered', 'failed')", name="ck_feedback_chat_status"),
    )
    op.create_index("ix_feedback_chat_tenant_session_created", "feedback_chat_messages", ["tenant_id", "session_id", "created_at"])

    if op.get_bind().dialect.name == "postgresql":
        _enable_rls()
        _create_dispatch_summary_triggers()
        _create_candidate_workspace_revision_retention_function()


def downgrade() -> None:
    raise NotImplementedError("The disposable-database baseline is irreversible")
