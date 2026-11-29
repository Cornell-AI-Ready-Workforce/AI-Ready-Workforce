-- Run this immediately before the API and worker roll, with no feedback chat in use.
-- The old image writes role 'coach', which the new CHECK rejects, and it cannot read role 'assistant'.
-- To return to the old image, run the reverse statements at the end of this file first.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261004_0001_workspace_restore']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261004_0001_workspace_restore before this one-shot';
    END IF;
END $$;

ALTER TABLE feedback_chat_messages NO FORCE ROW LEVEL SECURITY;
ALTER TABLE feedback_chat_messages DROP CONSTRAINT ck_feedback_chat_role;
UPDATE feedback_chat_messages SET role = 'assistant' WHERE role = 'coach';
ALTER TABLE feedback_chat_messages ADD CONSTRAINT ck_feedback_chat_role
    CHECK (role IN ('candidate', 'assistant'));
ALTER TABLE feedback_chat_messages FORCE ROW LEVEL SECURITY;

UPDATE alembic_version SET version_num = '20261004_0002_feedback_assistant'
    WHERE version_num = '20261004_0001_workspace_restore';

COMMIT;

-- BEGIN;
-- SET LOCAL lock_timeout = '5s';
-- SET LOCAL statement_timeout = '60s';
-- DO $$ BEGIN
--     IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261004_0002_feedback_assistant']::varchar[] THEN
--         RAISE EXCEPTION 'alembic_version was not 20261004_0002_feedback_assistant before this one-shot';
--     END IF;
-- END $$;
-- ALTER TABLE feedback_chat_messages NO FORCE ROW LEVEL SECURITY;
-- ALTER TABLE feedback_chat_messages DROP CONSTRAINT ck_feedback_chat_role;
-- UPDATE feedback_chat_messages SET role = 'coach' WHERE role = 'assistant';
-- ALTER TABLE feedback_chat_messages ADD CONSTRAINT ck_feedback_chat_role
--     CHECK (role IN ('candidate', 'coach'));
-- ALTER TABLE feedback_chat_messages FORCE ROW LEVEL SECURITY;
-- UPDATE alembic_version SET version_num = '20261004_0001_workspace_restore'
--     WHERE version_num = '20261004_0002_feedback_assistant';
-- COMMIT;
