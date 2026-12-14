from __future__ import annotations

import csv
import io
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.exc import SQLAlchemyError

from app.db.router import TenantRoutingError, get_session_for_tenant
from app.models.assessments import (
    AssessmentParticipantModel,
    AssessmentRunModel,
)
from app.events.timebox import PAUSE_EVENTS
from app.models.events import (
    EventLogModel,
)
from app.services.exporting import assert_export_headers_safe


EVENT_EXPORT_CSV_HEADER = [
    "run_id",
    "session_id",
    "event_type",
    "stream_position",
    "occurred_at",
    "schema_version",
    "actor",
]


class CohortExportNotFoundError(RuntimeError):
    pass


class CohortExportUnavailableError(RuntimeError):
    pass


def assessment_run_event_export_csv(*, run_id: UUID, tenant_id: str) -> str:
    assert_export_headers_safe(EVENT_EXPORT_CSV_HEADER)
    statement = (
        select(
            EventLogModel.session_id,
            EventLogModel.event_type,
            EventLogModel.stream_position,
            EventLogModel.occurred_at,
            EventLogModel.schema_version,
            EventLogModel.actor,
        )
        .join(
            AssessmentParticipantModel,
            and_(
                AssessmentParticipantModel.organization_id
                == EventLogModel.tenant_id,
                AssessmentParticipantModel.session_id == EventLogModel.session_id,
            ),
        )
        .where(EventLogModel.tenant_id == tenant_id)
        .where(EventLogModel.event_type.not_in(PAUSE_EVENTS))
        .where(AssessmentParticipantModel.organization_id == tenant_id)
        .where(AssessmentParticipantModel.run_id == str(run_id))
        .where(AssessmentParticipantModel.is_preview.is_(False))
        .order_by(
            EventLogModel.occurred_at,
            EventLogModel.session_id,
            EventLogModel.stream_position,
        )
    )
    try:
        with get_session_for_tenant(tenant_id) as db:
            run_exists = db.execute(
                select(AssessmentRunModel.id)
                .where(AssessmentRunModel.id == str(run_id))
                .where(AssessmentRunModel.organization_id == tenant_id)
            ).scalar_one_or_none()
            if run_exists is None:
                raise CohortExportNotFoundError("assessment run not found")
            rows = db.execute(statement).all()
    except CohortExportNotFoundError:
        raise
    except (SQLAlchemyError, TenantRoutingError) as exc:
        raise CohortExportUnavailableError(
            "cohort event export data store is unavailable"
        ) from exc

    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=EVENT_EXPORT_CSV_HEADER,
        lineterminator="\n",
    )
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                "run_id": str(run_id),
                "session_id": str(row.session_id),
                "event_type": row.event_type,
                "stream_position": str(row.stream_position),
                "occurred_at": row.occurred_at.isoformat(),
                "schema_version": row.schema_version,
                "actor": row.actor,
            }
        )
    return buffer.getvalue()
