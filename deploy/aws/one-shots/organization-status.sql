-- WS23 organization status: 20261004_0002_feedback_assistant -> 20261006_0001_org_status.
-- Additive: existing rows read 'active'. Run before roll-api-worker; the old
-- image ignores the column. Any failure rolls back whole.
BEGIN;

SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$ BEGIN
    IF (SELECT array_agg(version_num) FROM alembic_version) IS DISTINCT FROM ARRAY['20261004_0002_feedback_assistant']::varchar[] THEN
        RAISE EXCEPTION 'alembic_version was not 20261004_0002_feedback_assistant before this one-shot';
    END IF;
END $$;

ALTER TABLE organizations ADD COLUMN status TEXT DEFAULT 'active' NOT NULL;

ALTER TABLE organizations ADD CONSTRAINT ck_organizations_status CHECK (status IN ('active', 'suspended', 'archived'));

UPDATE alembic_version SET version_num='20261006_0001_org_status' WHERE version_num='20261004_0002_feedback_assistant';

COMMIT;
