-- ADR 0028: family activation version counter and C7 retained feedback content.
-- Run immediately before roll-api-worker with no pilot sessions starting.
-- The old image fails on family reads after this runs.
-- Before rolling back to the old image, reverse the family schema with:
-- ALTER TABLE public.task_families
--     ALTER COLUMN version TYPE varchar(32) USING version::text,
--     DROP COLUMN activated_at;
-- Run once: ADD COLUMN must fail on rerun so USING 1 cannot reset live counters.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

-- The migration owner has NOBYPASSRLS; lift FORCE only inside this transaction.
ALTER TABLE public.task_families NO FORCE ROW LEVEL SECURITY;
ALTER TABLE public.audit_logs NO FORCE ROW LEVEL SECURITY;

ALTER TABLE public.task_families
    ALTER COLUMN version DROP DEFAULT,
    ALTER COLUMN version TYPE integer USING 1,
    ALTER COLUMN version SET DEFAULT 1,
    ALTER COLUMN version SET NOT NULL,
    ADD COLUMN activated_at timestamptz NOT NULL DEFAULT now();

UPDATE public.task_families AS family
SET activated_at = latest.created_at
FROM (
    SELECT tenant_id, resource_id, max(created_at) AS created_at
    FROM public.audit_logs
    WHERE resource_type = 'task_family'
    GROUP BY tenant_id, resource_id
) AS latest
WHERE family.tenant_id = latest.tenant_id
    AND family.id = latest.resource_id;

ALTER TABLE public.sessions
    ADD COLUMN IF NOT EXISTS feedback_instance_content JSON;

ALTER TABLE public.task_families FORCE ROW LEVEL SECURITY;
ALTER TABLE public.audit_logs FORCE ROW LEVEL SECURITY;

COMMIT;
