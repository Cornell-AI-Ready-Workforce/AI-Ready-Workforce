"""Add revocable operator API keys and the key id on the operator audit chain."""
from alembic import op
import sqlalchemy as sa

revision = "20261102_0002_operator_api_keys"
down_revision = "20261020_0001_submit_source"
branch_labels = None
depends_on = None

_OPERATOR = "current_setting('app.actor_type', true) = 'platform_operator'"
# Authentication reads the one row whose digest it computed from the presented key.
_DIGEST = "key_hash = NULLIF(current_setting('app.operator_api_key_digest', true), '')"


def upgrade():
    op.create_table(
        "operator_api_keys",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.String(255), nullable=True),
        sa.UniqueConstraint("key_hash", name="uq_operator_api_keys_key_hash"),
        sa.CheckConstraint("char_length(btrim(label)) BETWEEN 1 AND 100", name="ck_operator_api_keys_label"),
        sa.CheckConstraint("key_hash ~ '^[0-9a-f]{64}$'", name="ck_operator_api_keys_key_hash"),
        sa.CheckConstraint("(revoked_at IS NULL) = (revoked_by IS NULL)", name="ck_operator_api_keys_revoked"),
    )
    op.execute("ALTER TABLE operator_api_keys ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE operator_api_keys FORCE ROW LEVEL SECURITY")
    # No DELETE policy: revocation is an UPDATE and rows stay as the record of every key.
    op.execute(f"CREATE POLICY operator_select ON operator_api_keys FOR SELECT USING ({_OPERATOR})")
    op.execute(f"CREATE POLICY operator_insert ON operator_api_keys FOR INSERT WITH CHECK ({_OPERATOR})")
    op.execute(
        f"CREATE POLICY operator_update ON operator_api_keys FOR UPDATE USING ({_OPERATOR}) WITH CHECK ({_OPERATOR})"
    )
    op.execute(f"CREATE POLICY key_digest_select ON operator_api_keys FOR SELECT USING ({_DIGEST})")
    # Default privileges can grant DELETE on new tables, so revoke it explicitly.
    op.execute("""DO $$ DECLARE r text; BEGIN
        FOREACH r IN ARRAY ARRAY['aiw_app', 'aiw_app_test'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                EXECUTE format('GRANT SELECT, INSERT, UPDATE ON operator_api_keys TO %I', r);
                EXECUTE format('REVOKE DELETE ON operator_api_keys FROM %I', r);
            END IF;
        END LOOP;
    END $$""")
    op.add_column("platform_operator_audit_logs", sa.Column("api_key_id", sa.String(36), nullable=True))


def downgrade():
    # api_key_id is a hash input: dropping it would break the chain at the first keyed row.
    db = op.get_bind()
    # The lock waits for in-flight audit writes and blocks new ones until this transaction ends.
    db.execute(sa.text("LOCK TABLE platform_operator_audit_logs IN ACCESS EXCLUSIVE MODE"))
    if db.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM platform_operator_audit_logs WHERE api_key_id IS NOT NULL)")
    ).scalar():
        raise RuntimeError(
            "Refusing to downgrade: platform_operator_audit_logs has rows with api_key_id, "
            "which their entry hashes include"
        )
    op.drop_column("platform_operator_audit_logs", "api_key_id")
    op.drop_table("operator_api_keys")
