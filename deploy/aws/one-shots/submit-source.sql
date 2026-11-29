-- Issue #470: 20261018_0004_participant_reads -> 20261020_0001_submit_source.
-- Run between batches with no active participants and the worker scaled to 1, before rolling the API and worker.
-- After the new image is live, run submit-source-replay.sql; its UPDATE touches only NULL submit_source rows.
-- SQL repeats the Alembic migration for the production one-shot runner; the parity test covers both paths.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261018_0004_participant_reads']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261018_0004_participant_reads before this one-shot';
    END IF;
END $$;

ALTER TABLE public.sessions ADD COLUMN submit_source varchar(16);

-- Begin Backfill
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
-- End Backfill

ALTER TABLE public.sessions ADD CONSTRAINT ck_sessions_submit_source
    CHECK (submit_source IN ('participant', 'timebox', 'autorevoke', 'run_close'));
CREATE INDEX ix_sessions_timebox_sweep ON public.sessions (tenant_id, id)
    WHERE status = 'active' OR (status = 'submitted' AND submit_source IN ('timebox', 'autorevoke'));

UPDATE alembic_version SET version_num='20261020_0001_submit_source' WHERE version_num='20261018_0004_participant_reads';
COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261020_0001_submit_source']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261020_0001_submit_source before this one-shot';
--     END IF;
-- END $$;
-- DROP INDEX public.ix_sessions_timebox_sweep;
-- ALTER TABLE public.sessions DROP CONSTRAINT ck_sessions_submit_source;
-- ALTER TABLE public.sessions DROP COLUMN submit_source;
-- UPDATE alembic_version SET version_num='20261018_0004_participant_reads' WHERE version_num='20261020_0001_submit_source';
-- COMMIT;
