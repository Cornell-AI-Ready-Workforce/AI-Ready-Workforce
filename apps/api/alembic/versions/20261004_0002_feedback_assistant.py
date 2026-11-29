"""Rename the stored feedback assistant role."""
from alembic import op

revision = "20261004_0002_feedback_assistant"
down_revision = "20261004_0001_workspace_restore"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("ALTER TABLE feedback_chat_messages NO FORCE ROW LEVEL SECURITY")
    op.drop_constraint("ck_feedback_chat_role", "feedback_chat_messages", type_="check")
    op.execute("UPDATE feedback_chat_messages SET role = 'assistant' WHERE role = 'coach'")
    op.create_check_constraint("ck_feedback_chat_role", "feedback_chat_messages", "role IN ('candidate', 'assistant')")
    op.execute("ALTER TABLE feedback_chat_messages FORCE ROW LEVEL SECURITY")


def downgrade():
    op.execute("ALTER TABLE feedback_chat_messages NO FORCE ROW LEVEL SECURITY")
    op.drop_constraint("ck_feedback_chat_role", "feedback_chat_messages", type_="check")
    op.execute("UPDATE feedback_chat_messages SET role = 'coach' WHERE role = 'assistant'")
    op.create_check_constraint("ck_feedback_chat_role", "feedback_chat_messages", "role IN ('candidate', 'coach')")
    op.execute("ALTER TABLE feedback_chat_messages FORCE ROW LEVEL SECURITY")
