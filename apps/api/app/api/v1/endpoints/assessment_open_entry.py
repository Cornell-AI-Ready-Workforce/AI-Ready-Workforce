from fastapi import APIRouter, Depends, Header, Response, status

from app.core.rate_limit import RATE_LIMIT_WINDOW_SECONDS, assessment_public_rate_limit, rate_limit
from app.schemas.assessments import OpenEntryRequest, StudyEntryResponse
from app.services.assessment_runs_entry import enter_open_participant

router = APIRouter()


@router.post(
    "/v1/assessment-open-entry",
    response_model=StudyEntryResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": StudyEntryResponse, "description": "Repeat arrival resumed"},
        404: {"description": "Unknown link or mismatched visitor id"},
        409: {"description": "Assessment run is closed"},
        429: {"description": "Rate limited"},
        503: {"description": "Open entry is not configured"},
    },
    dependencies=[
        Depends(
            rate_limit(
                "assessment_open_entry",
                limit=assessment_public_rate_limit,
                window_seconds=RATE_LIMIT_WINDOW_SECONDS,
            )
        )
    ],
)
def open_entry(
    payload: OpenEntryRequest, response: Response, x_aiw_org_slug: str | None = Header(default=None),
) -> StudyEntryResponse:
    participant, created = enter_open_participant(
        visitor_id=payload.visitor_id, key=payload.key, org_slug=x_aiw_org_slug,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return StudyEntryResponse(start_url=participant.start_url)
