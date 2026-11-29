"""Semantic acceptance cases for steps 4–6, not additional admission guards.

Each mutant must change the complete outcome on the synthetic differential
corpus, or have a full ordered-output no-effect proof. Step 7 owns any remaining rows.
Successful loading here keeps those experiments valid; it proves no semantic
equivalence. Mutants are written only into temporary, repinned contract trees.
"""

from copy import deepcopy

import pytest
from pending_mutants import pending_cases, replace_value, write_mutant
from rubric_fixture import inline_document

from aiw_scoring.rubric import load_rubric


def test_pending_engine_mutants_still_load(tmp_path):
    rows = pending_cases()
    assert rows and len({row["id"] for row in rows}) == len(rows)
    for row in rows:
        assert set(row) == {
            "id",
            "file",
            "json_path",
            "old_value",
            "new_value",
            "class",
            "status",
            "origin",
            "element_ids",
        } | ({"owner"} if row["status"] == "pending_engine" else set())
        assert row["status"] in {
            "pending_engine",
            "killed_step4",
            "killed_step5",
            "killed_step6",
            "no_legacy_effect",
        }
        if row["status"] == "pending_engine":
            assert row["owner"] == "step7"
        root = tmp_path / row["id"]
        load_rubric(write_mutant(root, row), root=root)


def test_pending_mutant_cannot_move_to_another_item_with_the_same_policy():
    case = next(row for row in pending_cases() if row["id"] == "item_failed_turn_to_standard")
    items = deepcopy(inline_document()["items"])
    index = int(case["json_path"].split("/")[1])
    other = next(
        i for i, row in enumerate(items) if i != index and row["policy"] == case["old_value"]
    )
    items[index], items[other] = items[other], items[index]
    with pytest.raises(AssertionError, match="mutant_element_id_mismatch"):
        replace_value(items, case)
