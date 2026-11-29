"""Record each scoring hedge attempt and its winner status."""
from alembic import op
import sqlalchemy as sa

revision = "20261012_0002_llm_hedge"
down_revision = "20261012_0001_llm_gateway"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("llm_call_records", sa.Column("hedge_role", sa.String(16), nullable=True))
    op.add_column("llm_call_records", sa.Column("winner", sa.Boolean(), nullable=True))


def downgrade():
    op.drop_column("llm_call_records", "winner")
    op.drop_column("llm_call_records", "hedge_role")
