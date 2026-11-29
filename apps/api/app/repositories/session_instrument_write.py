"""First-write validation under the session repository's row lock."""
from app.schemas.instrument_integrity import validated_snapshot_case


def frozen_instrument_values(session, row) -> dict:
    frozen = row.instrument_snapshot if row is not None else None
    incoming = session.instrument_snapshot
    if frozen:
        if incoming and incoming != frozen:
            raise ValueError("session_instrument_snapshot_immutable")
        # A row written by the previous image during the roll has no case columns yet.
        if row.instrument_case_id is not None:
            return {"instrument_snapshot": frozen}
        incoming = frozen
    case = validated_snapshot_case(incoming, tenant_id=session.tenant_id)
    return {
        "instrument_snapshot": incoming,
        "instrument_case_id": str(case.id),
        "instrument_case_title": case.title,
        "instrument_assessment_format": case.assessment_format,
    }
