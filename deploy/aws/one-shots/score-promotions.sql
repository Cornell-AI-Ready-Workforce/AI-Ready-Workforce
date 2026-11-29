-- Score promotions: 20261111_0001_judge_checkpoints -> 20261115_0001_score_promotions.
-- Apply before rolling the API and worker. The PostgreSQL parity test covers this production path and Alembic.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261111_0001_judge_checkpoints']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261111_0001_judge_checkpoints before this one-shot';
    END IF;
END $$;

CREATE TABLE score_promotions (
    session_id VARCHAR(36) NOT NULL,
    tenant_id VARCHAR(100) NOT NULL,
    prior_run_id VARCHAR(36) NOT NULL,
    promoted_run_id VARCHAR(36) NOT NULL,
    saved_report JSON NOT NULL,
    saved_view JSON,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (session_id),
    CONSTRAINT fk_score_promotions_session FOREIGN KEY (tenant_id, session_id)
        REFERENCES sessions (tenant_id, id),
    CONSTRAINT fk_score_promotions_prior_run FOREIGN KEY (tenant_id, prior_run_id)
        REFERENCES score_runs (tenant_id, id),
    CONSTRAINT fk_score_promotions_promoted_run FOREIGN KEY (tenant_id, promoted_run_id)
        REFERENCES score_runs (tenant_id, id)
);
CREATE INDEX ix_score_promotions_tenant_id ON score_promotions (tenant_id);
ALTER TABLE "score_promotions" ENABLE ROW LEVEL SECURITY;
ALTER TABLE "score_promotions" FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_select ON score_promotions FOR SELECT
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));
CREATE POLICY tenant_insert ON score_promotions FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));
CREATE POLICY tenant_update ON score_promotions FOR UPDATE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''))
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));
CREATE POLICY tenant_delete ON score_promotions FOR DELETE
    USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), ''));

DO $$ DECLARE r text; BEGIN
    FOREACH r IN ARRAY ARRAY['aiw_app','aiw_app_test'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
            EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON score_promotions TO %I',r);
        END IF;
    END LOOP;
END $$;

UPDATE alembic_version SET version_num='20261115_0001_score_promotions' WHERE version_num='20261111_0001_judge_checkpoints';
COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version)
--             IS DISTINCT FROM ARRAY['20261115_0001_score_promotions']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261115_0001_score_promotions before this one-shot';
--     END IF;
-- END $$;
-- DROP TABLE score_promotions;
-- UPDATE alembic_version SET version_num='20261111_0001_judge_checkpoints'
-- WHERE version_num='20261115_0001_score_promotions';
-- COMMIT;
