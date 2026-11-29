-- WS22 restore: 20261001_0001_job_trace -> 20261004_0001_workspace_restore.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261001_0001_job_trace']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261001_0001_job_trace before this one-shot';
    END IF;
END $$;

ALTER TABLE public.candidate_workspace_artifact_revisions
    DROP CONSTRAINT ck_candidate_workspace_revision_creation_reason,
    ADD CONSTRAINT ck_candidate_workspace_revision_creation_reason
    CHECK (creation_reason IN ('candidate_save', 'candidate_restore', 'changeset_apply', 'system_seed', 'import'));

ALTER TABLE public.candidate_workspace_artifact_revisions
    DROP CONSTRAINT ck_candidate_workspace_revision_attribution,
    ADD CONSTRAINT ck_candidate_workspace_revision_attribution
    CHECK ((creation_reason IN ('candidate_save', 'candidate_restore') AND created_by_actor = 'candidate' AND created_by_subject IS NOT NULL AND client_save_id IS NOT NULL AND created_from_changeset_id IS NULL) OR (creation_reason = 'changeset_apply' AND created_by_actor = 'assistant' AND created_by_subject IS NULL AND client_save_id IS NULL AND created_from_changeset_id IS NOT NULL) OR (creation_reason IN ('system_seed', 'import') AND created_by_subject IS NULL AND client_save_id IS NULL AND created_from_changeset_id IS NULL));

UPDATE alembic_version SET version_num='20261004_0001_workspace_restore' WHERE version_num='20261001_0001_job_trace';

COMMIT;
