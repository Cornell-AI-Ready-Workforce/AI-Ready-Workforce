"""Round 06 gate witnesses for ordered tier, lineage and artifact outcomes."""

import pytest
from tier_corpus import outcome

from aiw_scoring import draft11_tiers as legacy
from aiw_scoring import tiers
from aiw_scoring.rubric import load_rubric


@pytest.fixture(scope="module")
def spec():
    return load_rubric()


@pytest.mark.parametrize("variant", ["extra_field", "bogus_tier", "nonpending_item"])
def test_tier_validation_gate_refusals(spec, variant):
    rows = {key: dict(value) for key, value in spec.tiers.items()}
    if variant == "extra_field":
        rows["des_6"]["note"] = "x"
    elif variant == "bogus_tier":
        rows["des_6"]["tier"] = "bogus"
    else:
        rows["des_1"] = dict(tier="pending", guess=True)
    assert outcome(lambda: tiers.validate_tiers(spec, rows, allow_pending=True)) == outcome(
        lambda: legacy.validate_tiers(rows, allow_pending=True)
    )
