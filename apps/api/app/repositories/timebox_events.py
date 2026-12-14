"""Clock inputs retain the complete event envelope and its scoring trust checks."""
from contextlib import nullcontext

from sqlalchemy import select

from app.db.router import get_session_for_current_tenant
from app.events.timebox import PAUSE_EVENTS
from app.models.events import EventLogModel
from app.repositories.sql_store_domains.events import SQLEventMap

TIMEBOX_EVENT_TYPES = (
    "session_started", "session_timebox_tour_deferred",
    "session_timebox_started", "cowork_tour_terminated",
    *PAUSE_EVENTS,
)


def list_timebox_events(session_id, *, event_types=TIMEBOX_EVENT_TYPES, db=None) -> list[dict]:
    # A caller that holds the session lock passes its db, so the read joins that transaction.
    with nullcontext(db) if db is not None else get_session_for_current_tenant() as session:
        return [SQLEventMap._serialize(row) for row in session.scalars(
            select(EventLogModel).where(
                EventLogModel.session_id == str(session_id),
                EventLogModel.event_type.in_(event_types),
            ).order_by(EventLogModel.stream_position.asc())
        )]
