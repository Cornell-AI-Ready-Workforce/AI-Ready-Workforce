-- Issue #470: replay after the new API and worker images are live.
-- Fills only NULL submit_source rows written between the migration and rollout.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261020_0001_submit_source']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261020_0001_submit_source before this one-shot';
    END IF;
END $$;

DO $$
DECLARE
    tenant text;
    previous_tenant text := current_setting('app.current_tenant_id', true);
BEGIN
    FOR tenant IN SELECT id FROM organizations ORDER BY id LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        UPDATE sessions AS s SET submit_source = COALESCE((
            SELECT CASE e.payload ->> 'source'
                WHEN 'time_expired_freeze' THEN 'timebox'
                WHEN 'run_closed_freeze' THEN 'run_close'
                WHEN 'candidate_submit' THEN 'participant'
                ELSE 'participant'
            END
            FROM event_logs AS e
            WHERE e.tenant_id = s.tenant_id AND e.session_id = s.id
              AND e.event_type = 'session_submitted'
              AND e.producer = 'session_lifecycle'
              AND e.trust_class = 'server_authoritative'
            ORDER BY e.stream_position LIMIT 1
        ), 'participant')
        WHERE s.tenant_id = tenant AND s.submit_source IS NULL AND (
            s.status IN ('submitted', 'scored') OR (
            s.status = 'void' AND EXISTS (
                SELECT 1 FROM event_logs AS e
                WHERE e.tenant_id = s.tenant_id AND e.session_id = s.id
                  AND e.event_type = 'session_submitted'
                  AND e.producer = 'session_lifecycle'
                  AND e.trust_class = 'server_authoritative'
            )
            )
        );
    END LOOP;
    PERFORM set_config('app.current_tenant_id', COALESCE(previous_tenant, ''), true);
END $$;

COMMIT;
