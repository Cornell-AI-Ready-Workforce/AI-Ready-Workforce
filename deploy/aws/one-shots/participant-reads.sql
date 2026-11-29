-- Issue #406: 20261018_0003_staff_reads -> 20261018_0004_participant_reads.
-- Check pg_relation_size('event_logs') and pg_relation_size('assessment_participants') before running.
-- Run between batches with no active participants and the worker scaled to 1, before rolling the API and worker.
-- The one-shot runner executes one transaction, so indexes cannot use CONCURRENTLY.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261018_0003_staff_reads']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261018_0003_staff_reads before this one-shot';
    END IF;
END $$;

CREATE INDEX ix_event_logs_session_type_position ON public.event_logs (session_id, event_type, stream_position);

-- Build participant indexes after the rewrite so it does not rebuild them.
ALTER TABLE public.assessment_participants ADD COLUMN study_entry_participant_id text
    GENERATED ALWAYS AS ((launch_metadata -> 'external_ref') ->> 'participant_id') STORED;
CREATE INDEX ix_assessment_participants_tenant_source ON public.assessment_participants (tenant_id, source_session_id);
CREATE INDEX ix_assessment_participants_study_entry ON public.assessment_participants
    (tenant_id, run_id, study_entry_participant_id, created_at DESC)
    WHERE source_session_id IS NULL;

UPDATE alembic_version SET version_num='20261018_0004_participant_reads' WHERE version_num='20261018_0003_staff_reads';
COMMIT;

-- Reverse (run only after the API and worker are back on the old images):
-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261018_0004_participant_reads']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261018_0004_participant_reads before this one-shot';
--     END IF;
-- END $$;
-- DROP INDEX public.ix_assessment_participants_study_entry;
-- DROP INDEX public.ix_assessment_participants_tenant_source;
-- DROP INDEX public.ix_event_logs_session_type_position;
-- ALTER TABLE public.assessment_participants DROP COLUMN study_entry_participant_id;
-- UPDATE alembic_version SET version_num='20261018_0003_staff_reads' WHERE version_num='20261018_0004_participant_reads';
-- COMMIT;
