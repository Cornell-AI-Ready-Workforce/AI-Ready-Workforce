-- Cancel any active build from steps 1 to 5. Stopping its ECS client can leave the backend running.
SELECT pid, pg_cancel_backend(pid) AS cancel_requested
FROM pg_stat_activity
        WHERE datname = current_database() AND pid <> pg_backend_pid()
          AND backend_type = 'client backend' AND state = 'active'
          AND query ~* '(?n)^[[:blank:]]*CREATE INDEX CONCURRENTLY (ix_event_logs_session_started|ix_job_runs_tenant_created|ix_llm_call_records_tenant_created_at|ix_employee_links_tenant_batch_row|ix_employee_upload_batches_tenant_scenario)[[:space:]]+ON[[:space:]]+public[.]';
