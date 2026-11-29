"""Test fixtures only: put a stored session in a status that no production edge reaches."""

from sqlalchemy import update

from app.models.sessions import SessionModel
from app.repositories.runtime import session_repository
from app.repositories.store import store
from app.schemas.sessions import Session


def save_session_in_status(session: Session) -> Session:
    """Write the snapshot's status with no transition check, then save the rest of the snapshot.

    save_session sends a status change through transition_session_status, which refuses an undeclared
    edge such as created to scored. A fixture that starts a session in such a state uses this instead.
    """
    with store.sessions._session_factory() as db:
        db.execute(update(SessionModel).where(
            SessionModel.id == str(session.id), SessionModel.tenant_id == session.tenant_id,
        ).values(status=session.status))
        db.commit()
    return session_repository.save_session(session)


def submit_like_an_older_build(submit):
    """An older build committed the submit status alone, then crashed before its events, job and mirror (B-S2).

    Wraps session_repository.submit: the healer tests use it to leave that half-submitted row.
    """
    def older_submit(*args, effects=None, **kwargs):
        submit(*args, **kwargs)
        raise RuntimeError("injected_crash_after_status_write")
    return older_submit
