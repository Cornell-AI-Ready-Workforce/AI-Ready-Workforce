"""Allow candidate restore revisions with candidate attribution."""

from alembic import op

revision = "20261004_0001_workspace_restore"
down_revision = "20261001_0001_job_trace"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint(
        "ck_candidate_workspace_revision_creation_reason", "candidate_workspace_artifact_revisions", type_="check"
    )
    op.create_check_constraint(
        "ck_candidate_workspace_revision_creation_reason",
        "candidate_workspace_artifact_revisions",
        "creation_reason IN ('candidate_save', 'candidate_restore', 'changeset_apply', 'system_seed', 'import')",
    )
    op.drop_constraint(
        "ck_candidate_workspace_revision_attribution", "candidate_workspace_artifact_revisions", type_="check"
    )
    op.create_check_constraint(
        "ck_candidate_workspace_revision_attribution",
        "candidate_workspace_artifact_revisions",
        "(creation_reason IN ('candidate_save', 'candidate_restore') AND created_by_actor = 'candidate' AND created_by_subject IS NOT NULL AND client_save_id IS NOT NULL AND created_from_changeset_id IS NULL) OR (creation_reason = 'changeset_apply' AND created_by_actor = 'assistant' AND created_by_subject IS NULL AND client_save_id IS NULL AND created_from_changeset_id IS NOT NULL) OR (creation_reason IN ('system_seed', 'import') AND created_by_subject IS NULL AND client_save_id IS NULL AND created_from_changeset_id IS NULL)",
    )


def downgrade():
    op.drop_constraint(
        "ck_candidate_workspace_revision_creation_reason", "candidate_workspace_artifact_revisions", type_="check"
    )
    op.create_check_constraint(
        "ck_candidate_workspace_revision_creation_reason",
        "candidate_workspace_artifact_revisions",
        "creation_reason IN ('candidate_save', 'changeset_apply', 'system_seed', 'import')",
    )
    op.drop_constraint(
        "ck_candidate_workspace_revision_attribution", "candidate_workspace_artifact_revisions", type_="check"
    )
    op.create_check_constraint(
        "ck_candidate_workspace_revision_attribution",
        "candidate_workspace_artifact_revisions",
        "(creation_reason = 'candidate_save' AND created_by_actor = 'candidate' AND created_by_subject IS NOT NULL AND client_save_id IS NOT NULL AND created_from_changeset_id IS NULL) OR (creation_reason = 'changeset_apply' AND created_by_actor = 'assistant' AND created_by_subject IS NULL AND client_save_id IS NULL AND created_from_changeset_id IS NOT NULL) OR (creation_reason IN ('system_seed', 'import') AND created_by_subject IS NULL AND client_save_id IS NULL AND created_from_changeset_id IS NULL)",
    )
