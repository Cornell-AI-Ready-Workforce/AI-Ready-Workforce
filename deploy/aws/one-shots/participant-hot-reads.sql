-- Issue #408: 20261018_0001_filtered_reads -> 20261018_0002_hot_reads.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261018_0001_filtered_reads']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261018_0001_filtered_reads before this one-shot';
    END IF;
END $$;

CREATE INDEX ix_audit_logs_tenant_tail ON public.audit_logs (tenant_id, created_at, id);
CREATE INDEX ix_assessment_participants_tenant_group ON public.assessment_participants (tenant_id, attempt_group_id);

UPDATE alembic_version SET version_num='20261018_0002_hot_reads' WHERE version_num='20261018_0001_filtered_reads';
COMMIT;
