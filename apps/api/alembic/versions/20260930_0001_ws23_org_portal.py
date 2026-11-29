"""Organization portal credentials, features, and one-time setup links."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20260930_0001_ws23_org_portal"
down_revision = "20260811_0001"
branch_labels = None
depends_on = None

FEATURES = "'{dashboard,team,demo,cases,generator,assessments,cohorts,candidates,reports,review_queue,calibration,submissions,governance,ops}'::text[]"


def upgrade():
    op.add_column("organizations", sa.Column("allowed_email_domain", sa.String(253), nullable=True))
    op.add_column("organizations", sa.Column("staff_auth_mode", sa.String(16), nullable=False, server_default="sso"))
    op.create_check_constraint(
        "ck_organizations_staff_auth_mode", "organizations", "staff_auth_mode IN ('sso','password')"
    )
    op.create_check_constraint(
        "ck_organizations_password_domain",
        "organizations",
        "staff_auth_mode != 'password' OR allowed_email_domain IS NOT NULL",
    )
    op.add_column(
        "tenant_configs",
        sa.Column("portal_features", postgresql.ARRAY(sa.Text()), nullable=False, server_default=sa.text(FEATURES)),
    )
    op.alter_column("tenant_configs", "portal_features", server_default=sa.text("'{dashboard,team}'::text[]"))
    op.create_check_constraint(
        "ck_tenant_configs_portal_features",
        "tenant_configs",
        f"portal_features <@ {FEATURES} AND array_position(portal_features, NULL) IS NULL",
    )
    for name, typ in [
        ("password_hash", sa.Text()),
        ("password_set_at", sa.DateTime(timezone=True)),
        ("last_signed_in_at", sa.DateTime(timezone=True)),
    ]:
        op.add_column("memberships", sa.Column(name, typ, nullable=True))
    op.add_column("memberships", sa.Column("auth_version", sa.Integer(), nullable=False, server_default="0"))
    op.create_unique_constraint("uq_memberships_tenant_id_id", "memberships", ["tenant_id", "id"])
    op.create_index(
        "uq_memberships_ws23_user",
        "memberships",
        ["tenant_id", "user_id"],
        unique=True,
        postgresql_where=sa.text("role IN ('org_admin', 'org_staff')"),
    )
    op.create_check_constraint(
        "ck_memberships_password_pair", "memberships", "(password_hash IS NULL) = (password_set_at IS NULL)"
    )
    op.create_check_constraint("ck_memberships_auth_version", "memberships", "auth_version >= 0")
    op.create_table(
        "staff_setup_tokens",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(100), nullable=False),
        sa.Column("membership_id", sa.String(36), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("created_by", sa.String(100), nullable=False),
        sa.Column("created_by_actor_type", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["tenant_id", "membership_id"],
            ["memberships.tenant_id", "memberships.id"],
            name="fk_staff_setup_tokens_tenant_membership",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("expires_at > created_at", name="ck_staff_setup_tokens_expiry"),
        sa.CheckConstraint("created_by_actor_type IN ('staff', 'operator')", name="ck_staff_setup_tokens_actor"),
    )
    op.create_index("ix_staff_setup_tokens_tenant_id", "staff_setup_tokens", ["tenant_id"])
    op.create_index("ix_staff_setup_tokens_tenant_membership", "staff_setup_tokens", ["tenant_id", "membership_id"])
    op.create_index(
        "uq_staff_setup_tokens_unused",
        "staff_setup_tokens",
        ["tenant_id", "membership_id"],
        unique=True,
        postgresql_where=sa.text("consumed_at IS NULL AND revoked_at IS NULL"),
    )
    op.execute('ALTER TABLE "staff_setup_tokens" ENABLE ROW LEVEL SECURITY')
    op.execute('ALTER TABLE "staff_setup_tokens" FORCE ROW LEVEL SECURITY')
    predicate = "tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')"
    op.execute(f"CREATE POLICY tenant_access ON staff_setup_tokens USING ({predicate}) WITH CHECK ({predicate})")
    op.execute(
        "CREATE POLICY setup_digest_select ON staff_setup_tokens FOR SELECT USING (token_hash = NULLIF(current_setting('app.staff_setup_digest', true), ''))"
    )
    op.execute("""DO $$ DECLARE r text; BEGIN
        FOREACH r IN ARRAY ARRAY['aiw_app', 'aiw_app_test'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON staff_setup_tokens TO %I', r);
            END IF;
        END LOOP;
    END $$""")


def downgrade():
    db = op.get_bind()
    if db.execute(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM staff_setup_tokens) OR EXISTS (SELECT 1 FROM memberships WHERE password_hash IS NOT NULL OR role IN ('org_admin','org_staff')) OR EXISTS (SELECT 1 FROM organizations WHERE staff_auth_mode = 'password')"
        )
    ).scalar():
        raise RuntimeError("Refusing to discard populated WS23 portal data")
    op.drop_table("staff_setup_tokens")
    op.drop_index("uq_memberships_ws23_user", table_name="memberships")
    for name in ("ck_memberships_password_pair", "ck_memberships_auth_version", "uq_memberships_tenant_id_id"):
        op.drop_constraint(name, "memberships")
    for name in ("password_hash", "password_set_at", "last_signed_in_at", "auth_version"):
        op.drop_column("memberships", name)
    op.drop_constraint("ck_tenant_configs_portal_features", "tenant_configs")
    op.drop_column("tenant_configs", "portal_features")
    for name in ("ck_organizations_staff_auth_mode", "ck_organizations_password_domain"):
        op.drop_constraint(name, "organizations")
    op.drop_column("organizations", "staff_auth_mode")
    op.drop_column("organizations", "allowed_email_domain")
