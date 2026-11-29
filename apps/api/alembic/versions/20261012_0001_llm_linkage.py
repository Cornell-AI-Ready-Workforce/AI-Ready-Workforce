"""Link provider calls to assistant turns and steps."""
from alembic import op
import sqlalchemy as sa

revision = "20261012_0001_llm_linkage"
down_revision = "20261012_0002_llm_hedge"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("llm_call_records", sa.Column("assistant_turn_id", sa.String(36), nullable=True))
    op.add_column("llm_call_records", sa.Column("request_message_id", sa.String(36), nullable=True))
    op.add_column("llm_call_records", sa.Column("step_index", sa.Integer(), nullable=True))
    op.add_column("llm_call_records", sa.Column("tool_invocation_id", sa.String(36), nullable=True))
    op.create_index("ix_llm_call_records_session_turn", "llm_call_records", ["session_id", "assistant_turn_id"])


def downgrade():
    op.drop_index("ix_llm_call_records_session_turn", table_name="llm_call_records")
    for name in ("tool_invocation_id", "step_index", "request_message_id", "assistant_turn_id"):
        op.drop_column("llm_call_records", name)
