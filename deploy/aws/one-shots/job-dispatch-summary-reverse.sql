-- Use only after the previous dispatcher is live again.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT count(*) <> 1 OR count(*) FILTER (WHERE version_num IN ('20261209_0002_job_attempt_rules', '20261209_0003_dispatch_summary')) <> 1
            FROM public.alembic_version) THEN
        RAISE EXCEPTION 'job-dispatch-summary-reverse: unexpected database revision';
    END IF;
END $$;

LOCK TABLE public.job_runs IN SHARE ROW EXCLUSIVE MODE;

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

UPDATE public.alembic_version SET version_num = '20261209_0002_job_attempt_rules'
WHERE version_num = '20261209_0003_dispatch_summary';
COMMIT;
