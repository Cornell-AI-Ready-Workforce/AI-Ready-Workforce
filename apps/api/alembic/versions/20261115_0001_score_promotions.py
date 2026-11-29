"""Save serving rows for reversible operator promotion."""

from alembic import op
import sqlalchemy as sa

revision = "20261115_0001_score_promotions"
down_revision = "20261111_0001_judge_checkpoints"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "score_promotions",
        sa.Column("session_id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(100), nullable=False),
        sa.Column("prior_run_id", sa.String(36), nullable=False),
        sa.Column("promoted_run_id", sa.String(36), nullable=False),
        sa.Column("saved_report", sa.JSON(), nullable=False),
        sa.Column("saved_view", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "session_id"], ["sessions.tenant_id", "sessions.id"],
                                name="fk_score_promotions_session"),
        sa.ForeignKeyConstraint(["tenant_id", "prior_run_id"], ["score_runs.tenant_id", "score_runs.id"],
                                name="fk_score_promotions_prior_run"),
        sa.ForeignKeyConstraint(["tenant_id", "promoted_run_id"], ["score_runs.tenant_id", "score_runs.id"],
                                name="fk_score_promotions_promoted_run"),
    )
    op.create_index("ix_score_promotions_tenant_id", "score_promotions", ["tenant_id"])
    op.execute('ALTER TABLE "score_promotions" ENABLE ROW LEVEL SECURITY')
    op.execute('ALTER TABLE "score_promotions" FORCE ROW LEVEL SECURITY')
    predicate = "tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')"
    for command in ("SELECT", "INSERT", "UPDATE", "DELETE"):
        using = f"USING ({predicate})" if command != "INSERT" else ""
        check = f"WITH CHECK ({predicate})" if command in {"INSERT", "UPDATE"} else ""
        op.execute(f"CREATE POLICY tenant_{command.lower()} ON score_promotions FOR {command} {using} {check}")
    op.execute("""DO $$ DECLARE r text; BEGIN
        FOREACH r IN ARRAY ARRAY['aiw_app','aiw_app_test'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON score_promotions TO %I',r);
            END IF;
        END LOOP;
    END $$""")


def downgrade():
    op.drop_table("score_promotions")
