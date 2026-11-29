"""Negative legacy-admission cases built only in temporary copies."""

import pytest
from rubric_fixture import inline_document, write_document

from aiw_scoring.rubric import load_rubric


def row(document, group, item):
    return next(value for value in document[group] if value["id"] == item)


@pytest.mark.parametrize(
    "item,policy",
    [("des_20", "nonempty_failed_turn_inherit"), ("dis_3", "nonempty_failed_turn_inherit")],
)
def test_stage_members_cannot_claim_inherited_tiers(tmp_path, item, policy):
    document = inline_document()
    row(document, "items", item)["policy"] = policy
    with pytest.raises(ValueError, match="^tier_stage_policy_mismatch$"):
        load_rubric(write_document(tmp_path, document), root=tmp_path)
