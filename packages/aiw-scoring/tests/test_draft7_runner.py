"""Runner persistence, frozen receipts, report admission and panel agreement."""

from copy import deepcopy

import pytest
from draft7_fixture import FACTS

from aiw_scoring.step_prompts_v6 import study1_facts, validate_facts
from aiw_scoring.step_tiers_v6 import load_tiers


def test_tiers_exact_keys_guesses_and_study1_overlay():
    tiers = load_tiers(library_items=("dil_4",))
    assert len(tiers) == 41 and sum(e["guess"] for e in tiers.values()) == 17
    assert tiers["dil_4"] == dict(tier="hard", guess=True)
    before = deepcopy(FACTS)
    for task in (1, 2):
        facts = study1_facts(dict(task=task))
        assert facts["must_not_share"] == []
        assert facts["material_gaps"] == [f"t{task}_lunch_format", f"t{task}_lunch_reason"]
        assert facts["person_only_steps"] == []
    assert FACTS == before
    validate_facts(FACTS)
    with pytest.raises(ValueError, match="invalid_material_gaps"):
        validate_facts(dict(FACTS, material_gaps=["unknown"]))
