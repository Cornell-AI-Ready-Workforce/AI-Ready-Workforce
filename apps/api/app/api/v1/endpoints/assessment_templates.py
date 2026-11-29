from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import require_roles
from app.core.security import UserContext
from app.schemas.templates import (
    AssessmentCase,
    AssessmentHarnessResult,
    AssessmentTemplateCatalog,
    AssessmentTemplateDetail,
)
from app.services.platform_templates import (
    get_assessment_template_detail,
    list_assessment_template_catalog,
    validate_assessment_case,
)

router = APIRouter(prefix="/v1/assessment-templates", tags=["assessment-templates"])

StaffReader = Annotated[
    UserContext,
    Depends(require_roles("admin", "hiring_manager", "hiring_specialist", "developer")),
]


def _template_detail_or_404(template_id: str) -> AssessmentTemplateDetail:
    try:
        return get_assessment_template_detail(template_id)
    except KeyError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assessment template not found") from exc


@router.get("", response_model=AssessmentTemplateCatalog)
def list_assessment_templates(user: StaffReader) -> AssessmentTemplateCatalog:
    return list_assessment_template_catalog()


@router.get("/{template_id}", response_model=AssessmentTemplateDetail)
def get_assessment_template(template_id: str, user: StaffReader) -> AssessmentTemplateDetail:
    return _template_detail_or_404(template_id)


@router.post("/{template_id}/harness/validate", response_model=AssessmentHarnessResult)
def validate_template_case_harness(
    template_id: str,
    payload: AssessmentCase,
    user: StaffReader,
) -> AssessmentHarnessResult:
    _template_detail_or_404(template_id)
    if payload.template_id != template_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Assessment case template_id does not match route template.",
        )
    return validate_assessment_case(payload, template_id)
