"""The one insert of a new sessions row: staff creation, defense provisioning and assessment launch."""

from __future__ import annotations

from app.models.sessions import SessionModel
from app.repositories.session_instrument_write import frozen_instrument_values
from app.repositories.sql_store_domains.maps import SQLRowMap
from app.schemas.sessions import Session


def insert_session(db, session_map: SQLRowMap, session: Session) -> None:
    """Add the row in the caller's transaction; the caller commits. The frozen instrument is validated here."""
    payload = session.model_dump(mode="json")
    payload.update(frozen_instrument_values(session, None))
    payload["submit_source"] = session.submit_source
    db.add(SessionModel(**session_map._values_for_write(session.id, payload)))
