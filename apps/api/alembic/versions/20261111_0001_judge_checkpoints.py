"""Preserve validated judge dimensions across retryable score-job failures."""

from alembic import op
import sqlalchemy as sa

revision = "20261111_0001_judge_checkpoints"
down_revision = "20261110_0003_assignment_modes"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("score_runs", sa.Column("judge_checkpoint_provenance", sa.JSON(), nullable=True))
    op.create_table(
        "steps_judge_checkpoints",
        sa.Column("tenant_id", sa.String(100), primary_key=True),
        sa.Column("job_id", sa.String(36), primary_key=True),
        sa.Column("dimension", sa.String(32), primary_key=True),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("source_score_run_id", sa.String(36), nullable=False),
        sa.Column("source_job_attempt", sa.Integer(), nullable=False),
        sa.Column("payload_version", sa.Integer(), nullable=False),
        sa.Column("binding_sha256", sa.String(64), nullable=False),
        sa.Column("binding_manifest", sa.JSON(), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id", "session_id"], ["sessions.tenant_id", "sessions.id"],
                                name="fk_steps_checkpoint_session", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id", "job_id"], ["job_runs.tenant_id", "job_runs.id"],
                                name="fk_steps_checkpoint_job", ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["tenant_id", "source_score_run_id"], ["score_runs.tenant_id", "score_runs.id"],
                                name="fk_steps_checkpoint_source_run"),
        sa.CheckConstraint("dimension IN ('description','delegation','discernment','diligence')",
                           name="ck_steps_checkpoint_dimension"),
        sa.CheckConstraint("payload_version > 0 AND source_job_attempt > 0", name="ck_steps_checkpoint_versions"),
    )
    op.execute('ALTER TABLE "steps_judge_checkpoints" ENABLE ROW LEVEL SECURITY')
    op.execute('ALTER TABLE "steps_judge_checkpoints" FORCE ROW LEVEL SECURITY')
    predicate = "tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')"
    op.execute(f'CREATE POLICY tenant_access ON steps_judge_checkpoints USING ({predicate}) WITH CHECK ({predicate})')
    op.execute("""DO $$ DECLARE r text; BEGIN
        FOREACH r IN ARRAY ARRAY['aiw_app','aiw_app_test'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=r) THEN
                EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON steps_judge_checkpoints TO %I',r);
            END IF;
        END LOOP;
    END $$""")


def downgrade():
    op.drop_table("steps_judge_checkpoints")
    op.drop_column("score_runs", "judge_checkpoint_provenance")
