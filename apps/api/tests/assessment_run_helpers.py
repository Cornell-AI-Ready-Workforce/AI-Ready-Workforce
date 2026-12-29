import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.assessments import AssessmentParticipantModel
from app.models.events import AuditLogModel
from app.repositories.store import store
from app.services import (
    assessment_runs,
    assessment_runs_access,
    assessment_runs_assignment,
    assessment_runs_attempts,
    assessment_runs_invites,
    assessment_runs_lifecycle,
    assessment_runs_preflight,
    assessment_runs_records,
    assessment_runs_tokens,
)
from app.core import (
    assessment_runs_common,
)


def freeze_run_time(monkeypatch, clock):
    # The former module-wide clock patch covered all these lookup sites.
    for module in (
        assessment_runs,
        assessment_runs_access,
        assessment_runs_assignment,
        assessment_runs_attempts,
        assessment_runs_common,
        assessment_runs_invites,
        assessment_runs_lifecycle,
        assessment_runs_preflight,
        assessment_runs_records,
        assessment_runs_tokens,
    ):
        monkeypatch.setattr(module, "_now", clock)


def interrupt_autorevoke(monkeypatch, participant_id, *, legacy=False):
    """Stop before review queue repair. Older closures could commit without an audit."""
    from app.services.assessment_autorevoke import sweep_expired_assessment_participants

    def omit_audit(db, entry):
        assert entry["action"] == "revoke" and entry["resource_id"] == participant_id

    def interrupt(*args, **kwargs):
        raise RuntimeError("projection interrupted")

    with monkeypatch.context() as patch:
        if legacy:
            patch.setattr(store.audit_logs, "append_in_session", omit_audit)
        patch.setattr(assessment_runs, "_ensure_revoked_session_projection", interrupt)
        with pytest.raises(RuntimeError, match="assessment_autorevoke_participant_failures:1"):
            sweep_expired_assessment_participants()
    with SessionLocal() as db:
        revoked_at = db.get(AssessmentParticipantModel, participant_id).revoked_at
        assert revoked_at is not None
        audits = db.scalars(select(AuditLogModel.id).where(
            AuditLogModel.action == "revoke", AuditLogModel.resource_id == participant_id,
            AuditLogModel.created_at >= revoked_at,
        )).all()
        assert len(audits) == (0 if legacy else 1)
