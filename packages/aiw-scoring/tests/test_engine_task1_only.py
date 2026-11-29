"""Task-1-only bindings (S10 Goal 2; L500, facts-scope I3) on synthetic sheets."""

import hashlib
import json

import pytest
from binding_fixture import STUDY1_BINDING
from test_engine_packet import A1, A2, write_snapshot
from test_engine_score import RUBRIC, Stub, answers, rubric_tree, score, snapshot_rows

from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.rubric import RubricError, load_rubric
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.scenario_binding import load_binding

COHORT = [A1, A2]


def facts_rows(*tasks):
    def edit(document):
        rows = {row["task"]: row for row in document["facts"]}
        document["facts"] = [dict(rows[task]) for task in tasks]

    return edit


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("task1")
    _, single, overlay = rubric_tree(root / "single", edit=facts_rows(1))
    _, both, _ = rubric_tree(root / "both")
    snapshot = write_snapshot(root / "aiw-run-synthetic", snapshot_rows())
    return single, both, overlay, packet_inputs_from_snapshot(snapshot, [A1, A2], COHORT)


def run(world, sid, *, spec, **changes):
    single, both, overlay, inputs = world
    return score((spec, overlay, inputs, None), sid, **changes)


def test_a_task1_only_binding_loads_and_scores_a_task1_session(world):
    single, both, _, inputs = world
    assert [row["task"] for row in single.specification["facts_bindings"]] == [1]
    assert [row["task"] for row in single.binding.specification["facts"]] == [1]
    stub = Stub({dim: json.dumps(value) for dim, value in answers().items()})
    result = run(world, A1, spec=single, transport=stub, task1=None)
    assert len(stub.bodies) == 4 and None not in result.levels.values()
    assert result.levels == run(world, A1, spec=both, task1=None).levels


@pytest.mark.parametrize(
    "sid,context,code",
    [
        (A2, "own", "engine_score_task1_only_binding_task"),
        (A2, None, "engine_score_task1_only_binding_task"),
        (A1, "partner", "engine_score_task1_only_binding_context"),
    ],
)
def test_a_task1_only_binding_refuses_before_any_call(world, sid, context, code):
    single, _, _, inputs = world
    task1 = None if context is None else inputs[A2][1]
    stub = Stub({})
    with pytest.raises(ValueError, match=f"^{code}$"):
        run(world, sid, spec=single, transport=stub, task1=task1)
    assert stub.bodies == []


def test_a_two_task_binding_keeps_todays_checks(world):
    _, both, _, inputs = world
    with pytest.raises(ValueError, match="^task1_context_requires_task2$"):
        run(world, A1, spec=both, transport=Stub({}), task1=inputs[A2][1])
    with pytest.raises(ValueError, match="^engine_score_task2_requires_task1$"):
        run(world, A2, spec=both, transport=Stub({}), task1=None)


@pytest.mark.parametrize(
    "tasks,code",
    [
        ((2,), "binding_facts_tasks"),
        ((1, 1), "binding_facts_tasks"),
        ((2, 2), "binding_facts_tasks"),
        ((), "binding_schema_invalid"),
        ((1, 2, 2), "binding_schema_invalid"),
    ],
)
def test_other_task_sets_are_refused(tmp_path, tasks, code):
    with pytest.raises(RubricError) as raised:
        rubric_tree(tmp_path, edit=facts_rows(*tasks))
    assert raised.value.args == (code,)


def test_task_order_does_not_matter(tmp_path):
    _, spec, _ = rubric_tree(tmp_path, edit=facts_rows(2, 1))
    assert [row["task"] for row in spec.specification["facts_bindings"]] == [2, 1]


def digest(*values):
    return hashlib.sha256(
        json.dumps([thaw(v) for v in values], sort_keys=True).encode()
    ).hexdigest()


# Recorded with the S9 code: the Study 1 binding file and the loaded binding
# stay byte-identical (L500). S12 (L521) changed the bound rubric: draft 13 gained the
# count rule, the gate effects and dil_10, and the two meta-schema receipts changed. S13
# (L523) changed it again: the Description contract, its fault des_21 and its pins.
# L720 removed the measured share and updated the provenance and rubric schema receipts.
STUDY1 = dict(
    file="aa619117abd8b23878de32601abea37b4d4b1e3c56f7320030ae9463f57422c2",
    binding="8d12ec13652d7946a7dcfe30a441805c6b533d95b951e462acfa228fa85c4216",
    rubric="2ef4449a6d1f015201da7627648c6973ca83c25ff8723887b92b4cc16465cf86",
)


def test_the_study1_binding_and_its_loaded_result_keep_their_bytes():
    binding = load_binding(STUDY1_BINDING)
    spec = load_rubric(RUBRIC, binding=binding)
    assert hashlib.sha256(STUDY1_BINDING.read_bytes()).hexdigest() == STUDY1["file"]
    parts = (binding.specification, binding.overlay, binding.receipts, binding.sha256)
    assert digest(*parts) == STUDY1["binding"]
    assert digest(spec.specification, spec.receipts, spec.sha256) == STUDY1["rubric"]
