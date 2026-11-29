"""Keep provider timing, usage and scorer stage observations outside export schemas."""

from alembic import op
import sqlalchemy as sa

revision = "20261113_0001_call_metrics"
down_revision = "20261115_0001_score_promotions"
branch_labels = None
depends_on = None


def upgrade():
    for name in ("first_chunk_ms", "first_output_ms", "cached_tokens", "reasoning_tokens"):
        op.add_column("llm_call_records", sa.Column(name, sa.Integer(), nullable=True))
    op.add_column("llm_call_records", sa.Column("stage", sa.String(32), nullable=True))


def downgrade():
    op.drop_column("llm_call_records", "stage")
    for name in ("reasoning_tokens", "cached_tokens", "first_output_ms", "first_chunk_ms"):
        op.drop_column("llm_call_records", name)
