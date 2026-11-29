"""The blind calibration view of a submission: a pseudonymous queue item and the blindness receipt."""

from __future__ import annotations

import hashlib
import json
from uuid import UUID

from app.schemas.contracts import EmployerReviewQueueItem, ReviewBlindnessReceipt
from app.services.instrument_snapshot import rubric_from_snapshot


def blindness_receipt_for(session, reviewer_id: str) -> ReviewBlindnessReceipt:
    instrument_json = json.dumps(
        session.instrument_snapshot,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    instrument_hash = hashlib.sha256(instrument_json.encode("utf-8")).hexdigest()
    rubric = rubric_from_snapshot(session.instrument_snapshot)
    receipt_material = {
        "policy_version": "1.0",
        "tenant_id": session.tenant_id,
        "session_id": str(session.id),
        "reviewer_id": reviewer_id,
        "instrument_hash": instrument_hash,
        "rubric_version": rubric.version,
    }
    receipt_id = hashlib.sha256(
        json.dumps(receipt_material, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return ReviewBlindnessReceipt(
        receipt_id=receipt_id,
        instrument_hash=instrument_hash,
        rubric_version=rubric.version,
    )


def blind_item(item: EmployerReviewQueueItem, session_id: UUID) -> EmployerReviewQueueItem:
    pseudonym = hashlib.sha256(str(session_id).encode("utf-8")).hexdigest()[:8].upper()
    return item.model_copy(
        update={
            "candidate_id": f"blind-{pseudonym.lower()}",
            "candidate_label": f"Submission {pseudonym}",
            "candidate_email": None,
            "score_out_of_5": None,
            "flag_count": 0,
            "status": "open",
            "reason": "Blind calibration",
            "reviewer_note": None,
            "resolution": None,
            "reviewer_count": None,
            "required_reviewer_count": None,
            "current_user_has_reviewed": False,
        }
    )
