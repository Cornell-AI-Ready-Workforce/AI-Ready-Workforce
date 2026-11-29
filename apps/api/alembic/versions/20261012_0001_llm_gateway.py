"""Gateway response identifiers, timing, retries and deployment per LLM call."""
from alembic import op
import sqlalchemy as sa

revision = "20261012_0001_llm_gateway"
down_revision = "20261006_0001_org_status"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("llm_call_records", sa.Column("gateway_call_id", sa.String(64), nullable=True))
    op.add_column("llm_call_records", sa.Column("upstream_response_id", sa.String(128), nullable=True))
    op.add_column("llm_call_records", sa.Column("gateway_duration_ms", sa.Integer(), nullable=True))
    op.add_column("llm_call_records", sa.Column("gateway_overhead_ms", sa.Integer(), nullable=True))
    op.add_column("llm_call_records", sa.Column("gateway_attempted_retries", sa.Integer(), nullable=True))
    op.add_column("llm_call_records", sa.Column("gateway_attempted_fallbacks", sa.Integer(), nullable=True))
    op.add_column("llm_call_records", sa.Column("upstream_model", sa.String(128), nullable=True))


def downgrade():
    op.drop_column("llm_call_records", "upstream_model")
    op.drop_column("llm_call_records", "gateway_attempted_fallbacks")
    op.drop_column("llm_call_records", "gateway_attempted_retries")
    op.drop_column("llm_call_records", "gateway_overhead_ms")
    op.drop_column("llm_call_records", "gateway_duration_ms")
    op.drop_column("llm_call_records", "upstream_response_id")
    op.drop_column("llm_call_records", "gateway_call_id")
