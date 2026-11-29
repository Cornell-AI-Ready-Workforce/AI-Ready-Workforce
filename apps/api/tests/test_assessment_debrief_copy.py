"""The debrief section schema that the steps_v1 feedback builds (L539 retired the legacy section renderer)."""

import pytest
from pydantic import ValidationError

from app.schemas.contracts import FluencyDimensionSection


@pytest.mark.parametrize("invalid_score", [-0.01, 1.01])
def test_prior_attempt_score_rejects_out_of_range_values(invalid_score):
    payload = {
        "key": "delegation",
        "label": "Delegation",
        "definition": "Synthetic definition.",
        "subtitle": "Synthetic subtitle.",
        "score": 0.6,
        "prior_attempt_score": invalid_score,
    }

    with pytest.raises(ValidationError):
        FluencyDimensionSection.model_validate(payload)
