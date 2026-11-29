BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
CREATE TABLE IF NOT EXISTS session_classified_actions (
    id VARCHAR(36) PRIMARY KEY,
    tenant_id VARCHAR(100) NOT NULL,
    session_id VARCHAR(36) NOT NULL,
    classifier_version VARCHAR(100) NOT NULL,
    covered_from_position INTEGER NOT NULL,
    covered_to_position INTEGER NOT NULL,
    request_message_id VARCHAR(100),
    entry JSON NOT NULL,
    rejection_reasons JSON NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    CONSTRAINT fk_session_classified_actions_session_tenant
        FOREIGN KEY (tenant_id, session_id) REFERENCES sessions (tenant_id, id)
);
CREATE INDEX IF NOT EXISTS ix_session_classified_actions_tenant_id ON session_classified_actions (tenant_id);
CREATE INDEX IF NOT EXISTS ix_session_classified_actions_session_version ON session_classified_actions (tenant_id, session_id, classifier_version);
ALTER TABLE session_classified_actions ENABLE ROW LEVEL SECURITY;
ALTER TABLE session_classified_actions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_select ON session_classified_actions;
DROP POLICY IF EXISTS tenant_insert ON session_classified_actions;
DROP POLICY IF EXISTS tenant_update ON session_classified_actions;
DROP POLICY IF EXISTS tenant_delete ON session_classified_actions;
CREATE POLICY tenant_select ON session_classified_actions FOR SELECT
    USING (tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text);
CREATE POLICY tenant_insert ON session_classified_actions FOR INSERT
    WITH CHECK (tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text);
CREATE POLICY tenant_update ON session_classified_actions FOR UPDATE
    USING (tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text)
    WITH CHECK (tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text);
CREATE POLICY tenant_delete ON session_classified_actions FOR DELETE
    USING (tenant_id = nullif(current_setting('app.current_tenant_id', true), '')::text);
ALTER TABLE score_results ADD COLUMN IF NOT EXISTS classified_turns_reused INTEGER NOT NULL DEFAULT 0;
GRANT SELECT, INSERT, UPDATE, DELETE ON session_classified_actions TO aiw_app;
COMMIT;
