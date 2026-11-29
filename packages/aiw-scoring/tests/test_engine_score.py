"""engine_score.score_session end to end on synthetic snapshot rows and a stub transport."""

import hashlib
import json
import threading
from uuid import UUID

import pytest
from binding_fixture import write_binding
from draft7_fixture import choice, empty, issue
from rubric_fixture import copy_references, inline_document, repin
from test_engine_packet import A1, A2, B1, LABEL, ORDER, bodies, write_snapshot
from test_engine_request import facts_for

from aiw_scoring import engine_score
from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.engine_cell import CORE_FIELDS
from aiw_scoring.engine_context import build_context
from aiw_scoring.engine_packet import render_packet
from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.engine_runner import Response, TransportError
from aiw_scoring.engine_score import effective_facts, score_session
from aiw_scoring.rubric import SCHEMAS, load_rubric
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.scenario_binding import load_binding

RUBRIC = SCHEMAS / "study1-draft13.json"
DIMS = ORDER.lower().split(", ")
# L521 yes counts (all, medium or hard, hard): description 2/1/1, delegation 1/1/0,
# discernment 4/4/2 (L434 gave 3 from 5 points), diligence 4/2/0.
LEVELS = dict(description=3, delegation=2, discernment=5, diligence=4)
COHORT = [A1, A2, B1]


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def rubric_tree(root, sheets=None, *, overlay=None, item_21=True, **changes):
    """The draft 13 rubric bound to synthetic facts sheets by root/binding.json.

    The synthetic sheets have no request_email source, so the binding excludes none;
    its list replaces the rubric dil_9 list. ``changes`` replace binding keys. The base
    facts rows are repinned too, so the unbound gates (engine_port_panel) load the tree.
    ``item_21=False`` drops the L523 description_contract: the S12 rubric, which replays
    draft 11 runs byte for byte.
    """
    document = json.loads(RUBRIC.read_bytes())
    if not item_21:
        del document["description_contract"]
    copy_references(document, root)
    base = json.loads((root / document["base"]["file"]).read_bytes())
    copy_references(base, root)
    copy_references(inline_document(), root)
    sheets = sheets or {task: facts_for(task) for task in (1, 2)}
    changes = dict(source_exclusions=[]) | changes
    binding = load_binding(write_binding(root, sheets, overlay=overlay, **changes), root=root)
    for row in base["facts_bindings"]:
        # write_binding wrote the sheets and the overlay at the base pin paths.
        for pin in (row["approved"], row["overlay"]):
            pin["sha256"] = sha((root / pin["file"]).read_bytes())
        effective = effective_facts(sheets[row["task"]], thaw(binding.overlay))
        row["effective_sha256"] = sha(json.dumps(effective, sort_keys=True).encode())
    repin(root, document["base"], json.dumps(base).encode())
    path = root / "rubric.json"
    path.write_text(json.dumps(document))
    return path, load_rubric(path, root=root, binding=binding), engine_score.facts_overlay(binding)


def snapshot_rows():
    """test_engine_packet rows with hex revision ids, as packet ids in parse_packet need."""
    raw = json.dumps(bodies())
    for number in range(4):
        raw = raw.replace(f'"r{number}"', f'"{UUID(int=0x100 + number)}"')
    return json.loads(raw)


def answers(*, item_21=True):
    """Valid answers on the synthetic packet ids; each dimension reaches its LEVELS value.

    ``item_21=False`` gives the draft 11 Description answer, without des_off_topic (L523).
    """
    rows = {dim: empty(dim) for dim in DIMS}
    rows["description"].update(des_writes=dict(answer="yes", acts=["M1"]), des_goal=["M1"])
    if item_21:
        rows["description"]["des_off_topic"] = []
    rows["delegation"].update(del_choices=[choice(decided=["M2"])])
    rows["discernment"].update(
        dis_reasoned=[dict(act="M2")], dis_issues=[issue(raised="M1", closed="M2")]
    )
    rows["diligence"].update(
        dil_hand_edits=[dict(act="R3", effect="improves", tie="T1")],
        dil_general_checks=[dict(act="F2", basis="src")],
    )
    return rows


class Stub:
    """Reply to each body with the content for the dimension it names."""

    def __init__(self, contents):
        self.contents, self.bodies = contents, []

    def send(self, body):
        self.bodies.append(body)
        dim = json.loads(body)["response_format"]["json_schema"]["name"].removesuffix("_steps")
        reply = {"choices": [{"message": {"content": self.contents[dim]}}]}
        return Response(200, json.dumps(reply).encode())


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("score")
    _, spec, overlay = rubric_tree(root / "rubric")
    snapshot = write_snapshot(root / "aiw-run-synthetic", snapshot_rows())
    # A rubric bound to sheets whose version is not a label.
    sheets = {task: dict(facts_for(task), version=1) for task in (1, 2)}
    _, unlabelled, _ = rubric_tree(root / "unlabelled", sheets)
    return spec, overlay, packet_inputs_from_snapshot(snapshot, [A1, A2], COHORT), unlabelled


def score(world, sid, transport=None, **changes):
    spec, overlay, inputs, _ = world
    records, task1 = inputs[sid]
    contents = {dim: json.dumps(value) for dim, value in answers().items()}
    options = dict(
        facts=facts_for(records.task),
        rubric=spec,
        scenario_id="study1",
        transport=transport or Stub(contents),
        model="synthetic-model",
        reasoning_effort="high",
        dimension_order=DIMS,
        task1=task1,
        sleep=lambda _delay: None,
        jitter="low",
        budget=None,
        control=None,
    )
    return score_session(records, **(options | changes))


@pytest.mark.parametrize("sid,task", [(A1, 1), (A2, 2)])
def test_a_session_scores_end_to_end_through_the_engine_chain(world, sid, task):
    spec, overlay, inputs, _ = world
    records, task1 = inputs[sid]
    stub = Stub({dim: json.dumps(value) for dim, value in answers().items()})
    order = list(reversed(DIMS))
    result = score(world, sid, stub, dimension_order=order)
    assert (result.session_id, result.task) == (sid, task)
    assert (task1 is None) == (task == 1)
    header = ", ".join(dim.capitalize() for dim in order)
    packet = render_packet(records, dimension_order=header, facts_label=LABEL, task1=task1)
    assert result.packet == packet
    effective = effective_facts(facts_for(task), overlay)
    assert result.context == build_context(packet.text, effective, timing=True, spec=spec)
    assert list(result.cells) == list(result.levels) == list(result.runs) == order
    for dim in order:
        run = result.runs[dim]
        assert (run.stage, run.failure, len(run.stages)) == ("initial", None, 1)
        assert CORE_FIELDS <= result.cells[dim].keys()
        level = dict(level=LEVELS[dim], lower_bound=False)
        assert result.levels[dim] == level
        assert {k: result.cells[dim][k] for k in level} == level
    # One body builder: each sent body equals build_request with the sent nonce.
    # The dimensions run at the same time, so the bodies arrive in any order.
    sent = {json.loads(raw)["response_format"]["json_schema"]["name"]: raw for raw in stub.bodies}
    assert len(stub.bodies) == 4 and set(sent) == {f"{dim}_steps" for dim in order}
    for dim in order:
        raw = sent[f"{dim}_steps"]
        body = json.loads(raw)
        messages = build_messages(spec, dim, effective, packet.text)
        nonce = body["metadata"]["nonce"]
        expected = build_request(
            spec, dim, messages, facts=effective, model="synthetic-model", nonce=nonce
        )
        assert raw == json.dumps(expected).encode("utf-8")


def test_a_rejected_answer_leaves_the_cell_and_level_empty(world):
    contents = {dim: json.dumps(value) for dim, value in answers().items()}
    contents["diligence"] = "{}"
    result = score(world, A1, Stub(contents))
    assert result.runs["diligence"].failure == "invalid_answer"
    assert result.cells["diligence"] is None and result.levels["diligence"] is None
    assert result.levels["description"] == dict(level=3, lower_bound=False)


def other_scenario(world):
    return dict(facts=dict(facts_for(1), scenario="Another synthetic scenario"))


def unbound(world):
    return dict(rubric=load_rubric(RUBRIC))


def no_label(world):
    return dict(rubric=world[3], facts=dict(facts_for(1), version=1))


REFUSALS = [
    (A1, lambda world: dict(facts=facts_for(2)), "engine_score_facts_task_mismatch"),
    (
        A1,
        lambda world: dict(facts=dict(facts_for(1), task="1")),
        "engine_score_facts_task_mismatch",
    ),
    (A1, other_scenario, "engine_score_facts_scenario_mismatch"),
    (A1, unbound, "engine_score_binding_required"),
    # The session's scenario is not the binding's, or the caller gives none (F2).
    (A1, lambda world: dict(scenario_id="scenario_two"), "engine_score_session_scenario_mismatch"),
    (A1, lambda world: dict(scenario_id=None), "engine_score_session_scenario_mismatch"),
    (A1, lambda world: dict(scenario_id=""), "engine_score_session_scenario_mismatch"),
    (A1, no_label, "engine_score_facts_label_invalid"),
    (A2, lambda world: dict(task1=None), "engine_score_task2_requires_task1"),
    (A1, lambda world: dict(dimension_order=DIMS[:3]), "engine_score_dimension_order"),
    (A1, lambda world: dict(dimension_order=[*DIMS[:3], DIMS[0]]), "engine_score_dimension_order"),
    (A1, lambda world: dict(reasoning_effort="low"), "reasoning_effort_not_allowed"),
]


@pytest.mark.parametrize("sid,change,code", REFUSALS)
def test_refusals_use_fixed_codes_and_make_no_call(world, sid, change, code):
    stub = Stub({})
    with pytest.raises(ValueError, match=f"^{code}$"):
        score(world, sid, stub, **change(world))
    assert stub.bodies == []


def test_an_unknown_rubric_scorer_is_refused_before_validation(world, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("validate_context ran before the scorer check")

    monkeypatch.setattr(engine_score, "validate_context", forbidden)
    monkeypatch.setattr(engine_score, "SCORERS", ("draft_9", "draft_10"))
    stub = Stub({})
    with pytest.raises(ValueError, match="^engine_score_scorer_unknown$"):
        score(world, A1, stub)
    assert stub.bodies == []


def test_budget_is_per_dimension_and_passed_back(world):
    from aiw_scoring.step_scorer_retry import AttemptBudget

    budget = {dim: AttemptBudget() for dim in DIMS}
    result = score(world, A1, budget=budget)
    assert all(result.runs[dim].budget is budget[dim] for dim in DIMS)


class Fatal:
    """Count calls; every call gets the same fatal reply. Threads share the counter."""

    def __init__(self, reply):
        self.reply, self.calls, self.lock = reply, 0, threading.Lock()

    def send(self, body):
        with self.lock:
            self.calls += 1
        return self.reply


FATAL = [
    (Response(401), "authentication_failed"),
    (Response(403), "authentication_failed"),
    (TransportError("SSLCertVerificationError", certificate=True), "tls_verify_failed"),
]


@pytest.mark.parametrize("workers", [1, 4])
@pytest.mark.parametrize("reply,failure", FATAL)
def test_a_fatal_reply_stops_every_later_call_of_the_session(world, reply, failure, workers):
    stub = Fatal(reply)
    result = score(world, A1, stub, max_workers=workers)
    # In sequence the first call stops the rest; in parallel a call already sent finishes.
    assert (stub.calls == 1) if workers == 1 else (1 <= stub.calls <= len(DIMS))
    assert [result.runs[dim].failure for dim in DIMS] == [failure] * len(DIMS)
    assert all(result.cells[dim] is None and result.levels[dim] is None for dim in DIMS)
