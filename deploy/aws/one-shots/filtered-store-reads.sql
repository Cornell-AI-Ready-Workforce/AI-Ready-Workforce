-- Filtered store reads: 20261012_0001_llm_linkage -> 20261018_0001_filtered_reads.
-- Check pg_relation_size('job_runs') and pg_relation_size('audit_logs') before running.
-- Run between batches with the worker scaled to 1, before rolling the API and worker.
-- The one-shot runner executes one transaction, so indexes cannot use CONCURRENTLY.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261012_0001_llm_linkage']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261012_0001_llm_linkage before this one-shot';
    END IF;
END $$;

CREATE INDEX ix_job_runs_tenant_target_job ON public.job_runs (tenant_id, target_type, target_id, job_type);
CREATE INDEX ix_audit_logs_resource_tenant ON public.audit_logs (resource_id, tenant_id);
CREATE INDEX ix_human_reviews_tenant_reviewer ON public.human_reviews (tenant_id, reviewer_id);

UPDATE alembic_version SET version_num='20261018_0001_filtered_reads' WHERE version_num='20261012_0001_llm_linkage';

COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261018_0001_filtered_reads']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261018_0001_filtered_reads before this one-shot';
--     END IF;
-- END $$;
-- DROP INDEX public.ix_human_reviews_tenant_reviewer;
-- DROP INDEX public.ix_audit_logs_resource_tenant;
-- DROP INDEX public.ix_job_runs_tenant_target_job;
-- UPDATE alembic_version SET version_num='20261012_0001_llm_linkage' WHERE version_num='20261018_0001_filtered_reads';
-- COMMIT;
