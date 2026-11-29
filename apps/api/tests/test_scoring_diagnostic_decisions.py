"""The diagnostic retains calculation evidence without retaining candidate text."""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
import json

import pytest
from aiw_scoring.evidence_derivation import scoring_faults
from aiw_scoring.levels import derive_level
from aiw_scoring.rubric import SCHEMAS, load_rubric
from aiw_scoring.rubric_derivation import thaw

from scripts.scoring_diagnostics.decisions import capture_decision, replay_decision


@pytest.fixture(scope="module")
def rubric():
    return load_rubric(SCHEMAS / "study1-draft13.json")


def cell_for(rubric, dimension, *, yes=(), unknown=(), floor=None, leak=False, faults=None):
    items, statuses = [], {}
    for row in rubric.specification["items"]:
        if row["dimension"] != dimension:
            continue
        status = "yes" if row["id"] in yes else "cannot_assess" if row["id"] in unknown else "no"
        if row["kind"] == "graded":
            steps = {step["id"]: "yes" if step["id"] in yes else "no" for step in row["reduce"]["steps"]}
            statuses.update(steps)
            items.append(dict(id=row["id"], kind="graded", steps=steps, acts=["M1"],
                              points_possible=row["reduce"]["points_possible"],
                              points_earned=sum(value == "yes" for value in steps.values()), points_unknown=0,
                              hard_tier=rubric.tiers[row["hard_gate"]["tier_ref"]]["tier"]))
        else:
            statuses[row["id"]] = status
            items.append(dict(id=row["id"], tier=rubric.tiers[row["id"]]["tier"], status=status, acts=["M1"]))
    gates = {row["id"]: dict(status="no", acts=[]) for row in rubric.specification["gates"]
             if row["dimension"] == dimension}
    statuses.update({key: row["status"] for key, row in gates.items()})
    cell = dict(items=items, item_statuses=statuses, gates=gates, floor=floor,
                leak=leak, faults=faults or {}, cannot_assess=[], choice_gap=False)
    cell.update(derive_level(rubric, items, floor, scoring_faults(rubric, cell), leak, dimension=dimension))
    return cell


def capture(rubric, dim, cell):
    return capture_decision(dim, cell, rubric=rubric,
                            prepared=SimpleNamespace(parsed={"trace": [{"id": "M1", "text": "PRIVATE"}]}),
                            facts={"notes": "PRIVATE"})


def test_capture_replays_structural_decisions_after_original_text_is_discarded(rubric):
    cell = cell_for(rubric, "delegation", yes={"del_5", "del_6"})
    cell.update(raw_answer={"text": "PRIVATE"}, joined_answer={"notes": "PRIVATE"}, notes="PRIVATE")
    cell["items"][0]["quote"] = "PRIVATE"
    snapshot = json.loads(json.dumps(capture(rubric, "delegation", cell)))
    cell.clear()
    assert "PRIVATE" not in json.dumps(snapshot)
    assert snapshot["record"]["item_statuses"]["del_5"] == "yes"
    assert snapshot["calculation"]["items"][0]["acts"] == ["M1"]
    result = replay_decision(snapshot, rubric=rubric)
    assert result["matches"] is True
    assert result["calculated"]["level"] == 3
    assert result["calculated"]["yes"] == 2
    snapshot["expected"]["level"] = 1
    replay = replay_decision(snapshot, rubric=rubric)
    assert replay["calculated"]["level"] == 3
    assert replay["matches"] is False
    assert any(row["path"] == ["level"] for row in replay["differences"])


@pytest.mark.parametrize("field", ["status", "act", "gate", "item"])
def test_capture_refuses_nonstructural_strings(rubric, field):
    cell = cell_for(rubric, "delegation", yes={"del_5"})
    if field == "status":
        cell["items"][0]["status"] = "PRIVATE"
    elif field == "act":
        cell["items"][0]["acts"] = ["PRIVATE"]
    elif field == "gate":
        cell["gates"]["PRIVATE"] = dict(status="yes", acts=[])
    else:
        cell["items"][0]["id"] = "PRIVATE"
    with pytest.raises(ValueError, match="diagnostic_decision_invalid"):
        capture(rubric, "delegation", cell)


def test_replay_refuses_changed_assets_and_unclassified_fields(rubric):
    snapshot = capture(rubric, "delegation", cell_for(rubric, "delegation"))
    tiers = thaw(rubric.tiers)
    tiers["del_5"]["tier"] = "hard"
    with pytest.raises(ValueError, match="diagnostic_decision_assets_mismatch"):
        replay_decision(snapshot, rubric=replace(rubric, tiers=tiers))
    altered = deepcopy(snapshot)
    altered["calculation"]["items"][0]["notes"] = "PRIVATE"
    with pytest.raises(ValueError, match="diagnostic_decision_invalid"):
        replay_decision(altered, rubric=rubric)
