"""Bound participant event, entry, and next-attempt lookups (#406)."""
from alembic import op
import sqlalchemy as sa

revision = "20261018_0004_participant_reads"
down_revision = "20261018_0003_staff_reads"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_event_logs_session_type_position", "event_logs",
                    ["session_id", "event_type", "stream_position"])
    op.add_column("assessment_participants", sa.Column("study_entry_participant_id", sa.Text(),
        sa.Computed("(launch_metadata -> 'external_ref') ->> 'participant_id'", persisted=True)))
    op.create_index("ix_assessment_participants_tenant_source", "assessment_participants",
                    ["tenant_id", "source_session_id"])
    op.create_index("ix_assessment_participants_study_entry", "assessment_participants", [
        "tenant_id", "run_id",
        "study_entry_participant_id",
        sa.text("created_at DESC"),
    ], postgresql_where=sa.text("source_session_id IS NULL"))


def downgrade():
    op.drop_index("ix_assessment_participants_study_entry", table_name="assessment_participants")
    op.drop_index("ix_assessment_participants_tenant_source", table_name="assessment_participants")
    op.drop_index("ix_event_logs_session_type_position", table_name="event_logs")
    op.drop_column("assessment_participants", "study_entry_participant_id")
