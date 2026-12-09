-- Replace the trigger before repairing summaries. Both transactions must succeed before rolling.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version)
            IS DISTINCT FROM ARRAY['20261209_0002_job_attempt_rules']::varchar[] THEN
        RAISE EXCEPTION 'Apply job-attempt-rules.sql before job-dispatch-summary-lock.sql';
    END IF;
END $$;

LOCK TABLE public.job_runs IN SHARE ROW EXCLUSIVE MODE;

CREATE OR REPLACE FUNCTION refresh_job_dispatch_summary()
RETURNS TRIGGER AS $$
DECLARE
    affected_tenant TEXT;
    pending_delta INTEGER := 0;
    running_delta INTEGER := 0;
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

    INSERT INTO public.job_dispatch_summary (tenant_id, pending_count, running_count, updated_at)
    VALUES (affected_tenant, 0, 0, NOW())
    ON CONFLICT (tenant_id) DO NOTHING;

    PERFORM 1 FROM public.job_dispatch_summary WHERE tenant_id = affected_tenant FOR NO KEY UPDATE;

    -- At READ COMMITTED this statement sees job changes committed while the row lock waited.
    UPDATE public.job_dispatch_summary
    SET pending_count = GREATEST(0, pending_count + pending_delta),
        running_count = GREATEST(0, running_count + running_delta),
        last_pending_at = (
            SELECT updated_at FROM public.job_runs
            WHERE tenant_id = affected_tenant AND status IN ('pending', 'retrying')
            ORDER BY updated_at DESC LIMIT 1
        ),
        earliest_lease_expires_at = (
            SELECT lease_expires_at FROM public.job_runs
            WHERE tenant_id = affected_tenant AND status = 'running' AND lease_expires_at IS NOT NULL
            ORDER BY lease_expires_at LIMIT 1
        ),
        updated_at = NOW()
    WHERE tenant_id = affected_tenant;

    RETURN NULL;
END;
$$ LANGUAGE plpgsql;
COMMIT;

BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version)
            IS DISTINCT FROM ARRAY['20261209_0002_job_attempt_rules']::varchar[] THEN
        RAISE EXCEPTION 'Apply job-attempt-rules.sql before job-dispatch-summary-lock.sql';
    END IF;
END $$;

DO $$
DECLARE
    tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
BEGIN
    FOR tenant IN SELECT tenant_id FROM public.job_dispatch_summary ORDER BY tenant_id LOOP
        PERFORM 1 FROM public.job_dispatch_summary WHERE tenant_id = tenant FOR NO KEY UPDATE;
        PERFORM set_config('app.current_tenant_id', tenant, true);
        UPDATE public.job_dispatch_summary
        SET (pending_count, last_pending_at) = (
                SELECT count(*)::integer, max(updated_at) FROM public.job_runs
                WHERE tenant_id = tenant AND status IN ('pending', 'retrying')
            ),
            (running_count, earliest_lease_expires_at) = (
                SELECT count(*)::integer, min(lease_expires_at) FROM public.job_runs
                WHERE tenant_id = tenant AND status = 'running'
            ),
            updated_at = NOW()
        WHERE tenant_id = tenant;
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
END
$$;

UPDATE alembic_version SET version_num = '20261209_0003_dispatch_summary'
WHERE version_num = '20261209_0002_job_attempt_rules';
COMMIT;
