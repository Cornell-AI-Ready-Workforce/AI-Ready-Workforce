-- Judge checkpoints: 20261110_0003_assignment_modes -> 20261111_0001_judge_checkpoints.
-- Apply before rolling the API and worker. The PostgreSQL parity test covers this production path and Alembic.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261110_0003_assignment_modes']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261110_0003_assignment_modes before this one-shot';
    END IF;
END $$;

ALTER TABLE score_runs ADD COLUMN judge_checkpoint_provenance JSON;
CREATE TABLE steps_judge_checkpoints (
    tenant_id VARCHAR(100) NOT NULL,
    job_id VARCHAR(36) NOT NULL,
    dimension VARCHAR(32) NOT NULL,
    session_id VARCHAR(36) NOT NULL,
    source_score_run_id VARCHAR(36) NOT NULL,
    source_job_attempt INTEGER NOT NULL,
    payload_version INTEGER NOT NULL,
    binding_sha256 VARCHAR(64) NOT NULL,
    binding_manifest JSON NOT NULL,
    payload_sha256 VARCHAR(64) NOT NULL,
    payload JSON NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (tenant_id, job_id, dimension),
    CONSTRAINT fk_steps_checkpoint_session FOREIGN KEY (tenant_id, session_id)
        REFERENCES sessions (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_steps_checkpoint_job FOREIGN KEY (tenant_id, job_id)
        REFERENCES job_runs (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_steps_checkpoint_source_run FOREIGN KEY (tenant_id, source_score_run_id)
        REFERENCES score_runs (tenant_id, id),
    CONSTRAINT ck_steps_checkpoint_dimension CHECK (dimension IN ('description','delegation','discernment','diligence')),
    CONSTRAINT ck_steps_checkpoint_versions CHECK (payload_version > 0 AND source_job_attempt > 0)
);
ALTER TABLE "steps_judge_checkpoints" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "steps_judge_checkpoints" FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_access ON steps_judge_checkpoints
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));

DO $$ DECLARE r text; BEGIN
    FOREACH r IN ARRAY ARRAY['aiw_app','aiw_app_test'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
            EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON steps_judge_checkpoints TO %I',r);
        END IF;
    END LOOP;
END $$;

UPDATE alembic_version SET version_num='20261111_0001_judge_checkpoints' WHERE version_num='20261110_0003_assignment_modes';
COMMIT;
