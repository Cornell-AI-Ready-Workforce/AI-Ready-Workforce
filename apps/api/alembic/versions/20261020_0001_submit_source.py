"""Record submission provenance and bound active-session sweeps (#470)."""
from alembic import op
import sqlalchemy as sa

revision = "20261020_0001_submit_source"
down_revision = "20261018_0004_participant_reads"
branch_labels = None
depends_on = None


BACKFILL_SQL = """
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
"""


def upgrade():
    op.add_column("sessions", sa.Column("submit_source", sa.String(16), nullable=True))
    op.execute(BACKFILL_SQL)
    op.create_check_constraint("ck_sessions_submit_source", "sessions",
                               "submit_source IN ('participant', 'timebox', 'autorevoke', 'run_close')")
    op.create_index("ix_sessions_timebox_sweep", "sessions", ["tenant_id", "id"], postgresql_where=sa.text(
        "status = 'active' OR (status = 'submitted' AND submit_source IN ('timebox', 'autorevoke'))"))


def downgrade():
    op.drop_index("ix_sessions_timebox_sweep", table_name="sessions")
    op.drop_constraint("ck_sessions_submit_source", "sessions", type_="check")
    op.drop_column("sessions", "submit_source")
