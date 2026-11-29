"""Record the latest thought-summary heading of each workspace-turn call (L530)."""
from alembic import op
import sqlalchemy as sa

revision = "20261107_0001_thought_heading"
down_revision = "20261104_0001_hot_json_columns"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("llm_call_records", sa.Column("thought_heading", sa.String(160), nullable=True))


def downgrade():
    op.drop_column("llm_call_records", "thought_heading")
