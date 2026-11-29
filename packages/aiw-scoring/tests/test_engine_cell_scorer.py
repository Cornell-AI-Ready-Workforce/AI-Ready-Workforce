"""A saved cell's scorer selects its rules only after it is checked."""

import pytest

from aiw_scoring import tiers
from aiw_scoring.rubric import load_rubric

BAD = dict(missing={}, none=dict(scorer=None), unknown=dict(scorer="draft_12"))


def cell(**scorer):
    return dict(**scorer, items=[dict(id="zz_9")], item_statuses={"des_2": "yes"})


@pytest.mark.parametrize("bad", [*sorted(BAD), "older"])
def test_rubric_retier_refuses_a_cell_from_another_revision(bad):
    spec = load_rubric()
    scorer = dict(BAD, older=dict(scorer="draft_10"))[bad]
    with pytest.raises(ValueError, match="^tiers_cell_scorer_mismatch$"):
        tiers.retier(spec, cell(**scorer), {})
