BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version)
        IS DISTINCT FROM ARRAY['20261218_0001_result_per_run']::varchar[] THEN
        RAISE EXCEPTION 'score-result-unique-reverse requires the result per run revision';
    END IF;
END $$;

DROP INDEX public.uq_score_results_tenant_run;
UPDATE alembic_version SET version_num = '20261217_0001_tryout_keys'
WHERE version_num = '20261218_0001_result_per_run';
COMMIT;
