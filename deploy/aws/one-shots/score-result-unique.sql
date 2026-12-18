-- Preserve every result. A duplicate aborts the entire migration.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version)
        IS DISTINCT FROM ARRAY['20261217_0001_tryout_keys']::varchar[] THEN
        RAISE EXCEPTION 'score-result-unique requires the tryout keys revision';
    END IF;
    CREATE UNIQUE INDEX uq_score_results_tenant_run ON public.score_results (tenant_id, score_run_id);
EXCEPTION WHEN unique_violation THEN
    RAISE EXCEPTION 'Multiple score results exist for a run. No results changed.' USING ERRCODE = '23505';
END $$;

UPDATE alembic_version SET version_num = '20261218_0001_result_per_run'
WHERE version_num = '20261217_0001_tryout_keys';
COMMIT;
