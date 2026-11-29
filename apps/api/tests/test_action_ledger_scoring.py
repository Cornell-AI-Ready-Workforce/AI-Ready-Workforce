from __future__ import annotations

import pytest



@pytest.mark.parametrize("fields", [
    {"candidate_strength": "You asked the assistant to draft the agenda."},
    {"strength_action_id": "request:1"},
])
def test_not_observed_contract_forbids_strength_and_action(fields):
    from app.schemas.contracts import DimensionScoreOutput
    with pytest.raises(ValueError):
        DimensionScoreOutput(status="not_observed", key="description", rationale="Missing evidence.", opportunity_status="required_evidence_missing", not_observed_reason="Missing evidence.", **fields)
