"""The scorer is an explicit argument: no marker file selects the legacy rules."""

import dataclasses
import json

import pytest
from test_engine_package import MARKER, PACKAGE, package_copy, run_package, score_inputs
from test_engine_packet import A1, A2, ORDER, write_snapshot
from test_engine_request import facts_for
from test_engine_score import COHORT, LABEL, answers, rubric_tree, snapshot_rows

from aiw_scoring import (
    step_acts_v6,
    step_items_v6,
    step_join_v6,
    step_validation_v6,
)
from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.draft11_tiers import REMOVED_ITEMS
from aiw_scoring.engine_context import build_context
from aiw_scoring.engine_packet import render_packet
from aiw_scoring.engine_runner import DimensionRequest, validator
from aiw_scoring.engine_score import check_facts
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.step_context_contract_v6 import validate_context

# Per dimension, the first draft 11 removed-item field that draft 10 validation reads.
REMOVED_FIELDS = dict(
    description="des_leave_out",
    delegation="del_keeps_from_ai",
    discernment="dis_omission",
    diligence="dil_source_comparisons",
)


def test_removing_the_d11_marker_changes_nothing(tmp_path):
    assert (PACKAGE / MARKER).is_file()
    inputs = score_inputs(tmp_path / "world")
    marked = run_package(package_copy(tmp_path / "marked"), "score", inputs, cwd=tmp_path)
    site = package_copy(tmp_path / "unmarked", marker=False)
    assert not (site / "aiw_scoring" / MARKER).exists()
    unmarked = run_package(site, "score", inputs, cwd=tmp_path)
    assert unmarked["opened"] == marked["opened"] == []
    for sid in (A1, A2):
        assert unmarked[sid] == marked[sid]


@pytest.mark.parametrize("dimension", sorted(REMOVED_FIELDS))
def test_an_explicit_scorer_gets_its_own_rules(tmp_path, dimension):
    _, spec, overlay = rubric_tree(tmp_path / "rubric")
    snapshot = write_snapshot(tmp_path / "aiw-run-synthetic", snapshot_rows())
    records, _ = packet_inputs_from_snapshot(snapshot, [A1], COHORT)[A1]
    facts = check_facts(spec, 1, facts_for(1), overlay)
    packet = render_packet(records, dimension_order=ORDER, facts_label=LABEL, task1=None)
    context = build_context(packet.text, facts, timing=True, spec=spec)
    schema = generate_prompts(spec, facts).schemas[dimension]
    content = json.dumps(answers()[dimension])
    request = DimensionRequest(dimension, "synthetic-model", "high", facts, context, "draft_11")
    accepted, errors = validator(request, schema)(content)
    assert accepted is not None and errors == []
    # Draft 10 and draft 9 read every answer field, including those draft 11 removed.
    for scorer in ("draft_10", "draft_9"):
        with pytest.raises(KeyError, match=f"^'{REMOVED_FIELDS[dimension]}'$"):
            validator(dataclasses.replace(request, scorer=scorer), schema)(content)
    current = step_items_v6.active_items(dimension, facts, scorer="draft_11")
    older = step_items_v6.active_items(dimension, facts, scorer="draft_10")
    assert set(current) & REMOVED_ITEMS == set() and set(older) & REMOVED_ITEMS
    assert ("des_20" in current, "des_20" in older) == (dimension == "description", False)


# Keep scorer refusal at the scoring, correction and validation entry points.
HELPERS = dict(
    active_items=lambda scorer: step_items_v6.active_items("description", {}, scorer=scorer),
    actor_errors=lambda scorer: step_acts_v6.actor_errors("description", {}, {}, scorer=scorer),
    corrected_answer=lambda scorer: step_join_v6.corrected_answer(
        "description", {}, {}, scorer=scorer
    ),
    derive_v6=lambda scorer: step_join_v6.derive_v6("description", {}, {}, 2, {}, scorer=scorer),
    validate_context=lambda scorer: validate_context("synthetic", {}, {}, scorer=scorer),
    validate_v6=lambda scorer: step_validation_v6.validate_v6(
        "description", {}, {}, {}, scorer=scorer
    ),
)


@pytest.mark.parametrize("helper,scorer", [
    # Each helper wires the same guard. Check both rejected value classes once.
    *((helper, None) for helper in sorted(HELPERS)),
    ("active_items", "draft_12"),
])
def test_an_unknown_scorer_is_refused(helper, scorer):
    with pytest.raises(ValueError, match="^steps_v6_scorer_unknown$"):
        HELPERS[helper](scorer)
