-- A nonzero migrations task exit blocks every scale-rest service update.
BEGIN;
SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
SET LOCAL row_security = on;

DO $$
DECLARE
    tenant text;
    cutoff timestamptz := now() - interval '30 minutes';
BEGIN
    FOR tenant IN
        SELECT id FROM public.organizations
        UNION SELECT tenant_id FROM public.tenant_public_profiles
        UNION SELECT tenant_id FROM public.job_dispatch_summary
        UNION SELECT NULLIF(current_setting('aiw.migration_tenant_id', true), '')
            WHERE NULLIF(current_setting('aiw.migration_tenant_id', true), '') IS NOT NULL
    LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        IF EXISTS (
            SELECT FROM public.job_runs WHERE tenant_id = tenant
              AND job_type IN ('score', 'annotate_segments', 'feedback_chat_reply', 'export', 'research_export')
              AND status IN ('pending', 'retrying', 'running')
        ) THEN
            RAISE EXCEPTION 'open-work: jobs outstanding';
        END IF;
        IF EXISTS (
            SELECT FROM public.sessions WHERE tenant_id = tenant AND (created_at >= cutoff OR updated_at >= cutoff)
        ) OR EXISTS (
            SELECT FROM public.event_logs WHERE tenant_id = tenant AND created_at >= cutoff
        ) OR EXISTS (
            SELECT FROM public.score_runs WHERE tenant_id = tenant AND created_at >= cutoff
        ) OR EXISTS (
            SELECT FROM public.candidate_workspace_messages WHERE tenant_id = tenant AND created_at >= cutoff
        ) OR EXISTS (
            SELECT FROM public.candidate_workspace_artifact_revisions WHERE tenant_id = tenant AND created_at >= cutoff
        ) OR EXISTS (
            SELECT FROM public.candidate_workspace_tool_invocations WHERE tenant_id = tenant AND updated_at >= cutoff
        ) THEN
            RAISE EXCEPTION 'open-work: session activity within 30 minutes';
        END IF;
    END LOOP;
END $$;
ROLLBACK;
