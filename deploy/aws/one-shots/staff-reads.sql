-- Issue #405: 20261018_0002_hot_reads -> 20261018_0003_staff_reads.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261018_0002_hot_reads']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261018_0002_hot_reads before this one-shot';
    END IF;
END $$;

CREATE INDEX ix_fairness_smoke_runs_tenant_created ON public.fairness_smoke_runs (tenant_id, created_at);

UPDATE alembic_version SET version_num='20261018_0003_staff_reads' WHERE version_num='20261018_0002_hot_reads';
COMMIT;
