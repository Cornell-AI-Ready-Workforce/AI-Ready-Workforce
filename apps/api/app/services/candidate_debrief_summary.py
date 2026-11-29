"""L539 retired the candidate debrief summary job: a stored summary job fails on its next claim."""

from __future__ import annotations

from typing import NoReturn
from uuid import UUID

from app.models.jobs import JobRunModel
from app.repositories.runtime import scoring_repository
from app.schemas.score_protocols import UNSET_SCORING_PROTOCOL

CANDIDATE_DEBRIEF_SUMMARY_JOB_TYPE = "candidate_debrief_summary"


def fail_retired_summary_job(job: JobRunModel) -> NoReturn:
    """Fail permanently with the retired protocol: the session's served row, else unset.

    The ValueError classifies as validation_error, a permanent code, so the job never retries.
    """
    session_id = UUID(job.target_id)
    summary = scoring_repository.get_reports({session_id}, tenant_id=job.tenant_id).get(session_id)
    protocol = summary.score_result.scoring_protocol if summary is not None and summary.score_result.retired else UNSET_SCORING_PROTOCOL
    raise ValueError(f"scoring_protocol_retired:{protocol}")
