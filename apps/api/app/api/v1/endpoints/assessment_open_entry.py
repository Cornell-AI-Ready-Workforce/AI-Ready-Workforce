from typing import Annotated

from fastapi import APIRouter, Depends, Header, Response, status

from app.core.rate_limit import RATE_LIMIT_WINDOW_SECONDS, assessment_public_rate_limit, rate_limit
from app.schemas.assessments import OPEN_VISITOR_ID_PATTERN, OpenEntryRequest, OpenEntryView, StudyEntryResponse
from app.services.assessment_runs_entry import enter_open_participant, inspect_open_entry


router = APIRouter(tags=["assessment_runs"])


@router.get(
    "/v1/assessment-open-entry",
    response_model=OpenEntryView,
    responses={
        404: {"description": "Unknown organization or visitor"},
        409: {"description": "Assessment run is closed or unavailable"},
        410: {"description": "Assessment link expired"},
        429: {"description": "Rate limited"},
        503: {"description": "Open entry is not configured"},
    },
    dependencies=[Depends(rate_limit(
        "assessment_open_entry_view", limit=assessment_public_rate_limit, window_seconds=RATE_LIMIT_WINDOW_SECONDS,
    ))],
)
def open_entry_view(
    response: Response,
    x_aiw_open_visitor: Annotated[str | None, Header(pattern=OPEN_VISITOR_ID_PATTERN)] = None,
    x_aiw_org_slug: Annotated[str | None, Header(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=63)] = None,
) -> OpenEntryView:
    response.headers["Cache-Control"] = "private, no-store"
    return inspect_open_entry(visitor_id=x_aiw_open_visitor, org_slug=x_aiw_org_slug)


@router.post(
    "/v1/assessment-open-entry",
    response_model=StudyEntryResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": StudyEntryResponse, "description": "Repeat arrival resumed"},
        404: {"description": "Unknown link or mismatched visitor id"},
        409: {"description": "Assessment run is closed or the entry view changed"},
        429: {"description": "Rate limited"},
        503: {"description": "Open entry is not configured"},
    },
    dependencies=[Depends(rate_limit(
        "assessment_open_entry", limit=assessment_public_rate_limit, window_seconds=RATE_LIMIT_WINDOW_SECONDS,
    ))],
)
def open_entry(payload: OpenEntryRequest, response: Response) -> StudyEntryResponse:
    participant, created = enter_open_participant(
        visitor_id=payload.visitor_id, org_slug=payload.org_slug, view_version=payload.view_version,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return StudyEntryResponse(start_url=participant.start_url)
