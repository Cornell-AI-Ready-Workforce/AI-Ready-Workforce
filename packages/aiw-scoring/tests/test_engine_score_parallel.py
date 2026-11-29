"""score_session runs the 4 dimensions at the same time and returns the sequential result."""

import json
import random
import threading
import time

import pytest
from test_engine_packet import A1, A2, write_snapshot
from test_engine_request import facts_for
from test_engine_score import COHORT, DIMS, Stub, answers, rubric_tree, snapshot_rows

from aiw_scoring import engine_score
from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.engine_runner import Response
from aiw_scoring.engine_score import DIMENSION_ORDERS, score_session
from aiw_scoring.step_scorer_control import RunControl
from aiw_scoring.step_scorer_retry import AttemptBudget

# 2 of the 4 L494 cohort orders: each dimension holds another position in each.
ORDERS = [list(DIMENSION_ORDERS[1]), list(DIMENSION_ORDERS[2])]


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("parallel")
    _, spec, _ = rubric_tree(root / "rubric")
    snapshot = write_snapshot(root / "aiw-run-synthetic", snapshot_rows())
    return spec, packet_inputs_from_snapshot(snapshot, [A1, A2], COHORT)


def contents(**changes):
    return {dim: json.dumps(value) for dim, value in answers().items()} | changes


def dimension(body):
    return json.loads(body)["response_format"]["json_schema"]["name"].removesuffix("_steps")


def score(world, sid, transport, order, **changes):
    spec, inputs = world
    records, task1 = inputs[sid]
    options = dict(
        facts=facts_for(records.task),
        rubric=spec,
        scenario_id="study1",
        transport=transport,
        model="synthetic-model",
        reasoning_effort="high",
        dimension_order=order,
        task1=task1,
        sleep=lambda _delay: None,
        jitter="low",
        budget=None,
        control=None,
    )
    return score_session(records, **(options | changes))


def plain(result):
    """The whole SessionScore. Each call row loses only its random nonce and wall time."""
    runs = {
        dim: dict(
            vars(run),
            stages=[
                {k: v for k, v in row.items() if k not in ("nonce", "call_ms")}
                for row in run.stages
            ],
        )
        for dim, run in result.runs.items()
    }
    names = [list(result.runs), list(result.cells), list(result.levels)]
    head = (result.session_id, result.task, result.packet, result.context, result.tier_source)
    return head, names, runs, json.dumps(result.cells), json.dumps(result.levels)


class Overlap(Stub):
    """The first call of each dimension waits until the first calls of all 4 are in flight.

    Then the dimension that comes first in ``order`` replies last.
    """

    def __init__(self, contents, order):
        super().__init__(contents)
        self.barrier, self.spans = threading.Barrier(len(DIMS), timeout=10), {}
        self.delays = {dim: 0.02 * (len(order) - position) for position, dim in enumerate(order)}

    def send(self, body):
        first, start = dimension(body) not in self.spans, time.monotonic()
        self.spans.setdefault(dimension(body), [start])
        if first:
            self.barrier.wait()
            time.sleep(self.delays[dimension(body)])
        reply = super().send(body)
        if first:
            self.spans[dimension(body)].append(time.monotonic())
        return reply


@pytest.mark.parametrize("sid,answers_changed,order", [
    (A1, {}, ORDERS[0]),
    (A2, dict(diligence="{}"), ORDERS[1]),
])
def test_the_dimensions_overlap_and_equal_the_sequential_run(world, sid, answers_changed, order):
    sequential = score(world, sid, Stub(contents(**answers_changed)), order, max_workers=1)
    stub = Overlap(contents(**answers_changed), order)
    parallel = score(world, sid, stub, order)
    starts, ends = zip(*stub.spans.values(), strict=True)
    assert len(starts) == len(DIMS) and max(starts) < min(ends)
    assert plain(parallel) == plain(sequential)
    assert list(parallel.runs) == order
    # A2 also checks the 3 call rows of a dimension whose answers are all invalid.
    failures = {dim: run.failure for dim, run in parallel.runs.items() if run.failure}
    assert failures == ({} if sid == A1 else dict(diligence="invalid_answer"))
    assert sum(len(run.stages) for run in parallel.runs.values()) == len(stub.bodies)


class Calls(Stub):
    """Counts calls in flight; each call waits first, then a failing dimension raises.

    A failing dimension early in ``order`` raises late, and a passing dimension late in
    ``order`` replies late, so completion order is not dimension order.
    """

    def __init__(self, contents, order, fail=()):
        super().__init__(contents)
        self.fail, self.lock = set(fail), threading.Lock()
        self.delays = {
            dim: 0.05 * (len(order) - position) if dim in self.fail else 0.1 * (position + 1)
            for position, dim in enumerate(order)
        }
        self.active = self.peak = 0
        self.finished = []

    def send(self, body):
        with self.lock:
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(self.delays[dimension(body)])
            if dimension(body) in self.fail:
                raise ValueError(f"synthetic_send_failed_{dimension(body)}")
            reply = super().send(body)
            self.finished.append(dimension(body))
            return reply
        finally:
            with self.lock:
                self.active -= 1


@pytest.mark.parametrize("order", [ORDERS[0]])
def test_one_worker_runs_the_dimensions_one_by_one_in_order(world, order):
    stub = Calls(contents(), order)
    result = score(world, A1, stub, order, max_workers=1)
    assert stub.peak == 1 and [dimension(body) for body in stub.bodies] == order
    assert list(result.levels) == order and None not in result.levels.values()


def refuse(monkeypatch, refused):
    """derive_cell refuses the named dimensions with the derivation code."""
    derive = engine_score.derive_cell

    def patched(rubric, dim, *args):
        if dim in refused:
            raise ValueError("engine_score_validation_refused")
        return derive(rubric, dim, *args)

    monkeypatch.setattr(engine_score, "derive_cell", patched)


def sequential_finished(order, fail, refused):
    """The dimensions whose call finishes before the sequential loop raises."""
    done = []
    for dim in order:
        if dim in fail:
            break
        done.append(dim)
        if dim in refused:
            break
    return done


# Send failures, derivation refusals, and the code raised for each of the 2 ORDERS.
FAILURES = [
    # Two send failures: the first in dimension order is raised.
    (
        ("delegation", "diligence"),
        (),
        ("synthetic_send_failed_delegation", "synthetic_send_failed_diligence"),
    ),
    # A refusal and a send failure: the loop meets one first (a run before its derivation).
    (
        ("diligence",),
        ("description",),
        ("engine_score_validation_refused", "synthetic_send_failed_diligence"),
    ),
]


@pytest.mark.parametrize("workers,index,fail,refused,codes", [
    # Keep both failure priorities in sequence and full parallelism, plus queued work.
    (1, 0, *FAILURES[0]),
    (1, 1, *FAILURES[0]),
    (4, 0, *FAILURES[0]),
    (4, 1, *FAILURES[0]),
    (2, 0, *FAILURES[0]),
    (1, 0, *FAILURES[1]),
    (1, 1, *FAILURES[1]),
    (4, 0, *FAILURES[1]),
    (4, 1, *FAILURES[1]),
])
def test_a_failure_raises_the_sequential_code_after_every_run_stops(
    world, monkeypatch, fail, refused, codes, index, workers
):
    refuse(monkeypatch, refused)
    order, code = ORDERS[index], codes[index]
    stub = Calls(contents(), order, fail)
    with pytest.raises(ValueError, match=f"^{code}$"):
        score(world, A1, stub, order, max_workers=workers)
    # No call is in flight when score_session raises; no result is returned.
    # In parallel every other dimension finishes; in sequence the loop stops.
    assert stub.active == 0
    others = [dim for dim in order if dim not in fail]
    if workers == 1:
        assert stub.finished == sequential_finished(order, fail, refused)
    else:
        assert sorted(stub.finished) == sorted(others)


@pytest.mark.parametrize("value", [0, True, "4"])
def test_max_workers_must_be_a_positive_int(world, value):
    stub = Stub({})
    with pytest.raises(ValueError, match="^engine_score_max_workers_invalid$"):
        score(world, A1, stub, DIMS, max_workers=value)
    assert stub.bodies == []


def test_one_budget_object_for_two_dimensions_is_refused_in_parallel(world):
    shared = AttemptBudget()
    budget = {dim: AttemptBudget() for dim in DIMS} | dict(diligence=shared, delegation=shared)
    stub = Stub(contents())
    with pytest.raises(ValueError, match="^engine_score_budget_shared$"):
        score(world, A1, stub, DIMS, budget=budget)
    assert stub.bodies == []
    # One worker keeps the sequential behavior: the budget is shared in turn.
    result = score(world, A1, stub, DIMS, budget=budget, max_workers=1)
    assert result.runs["diligence"].budget is result.runs["delegation"].budget is shared
    assert shared.calls == 2


class Script(Stub):
    """Each dimension's scripted replies in call order, then its content. A dimension early
    in ``order`` waits longest before each reply, so it finishes last. Only the dimension's
    own thread reads its script."""

    def __init__(self, script, order):
        super().__init__(contents())
        self.script = {dim: list(replies) for dim, replies in script.items()}
        self.delays = {dim: 0.03 * (len(order) - position) for position, dim in enumerate(order)}

    def send(self, body):
        time.sleep(self.delays[dimension(body)])
        replies = self.script.get(dimension(body))
        if not replies:
            return super().send(body)
        self.bodies.append(body)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def test_a_caller_control_is_refused_in_parallel_before_any_call(world):
    for workers in (2, 4):
        control, stub = RunControl(), Stub(contents())
        with pytest.raises(ValueError, match="^engine_score_control_parallel$"):
            score(world, A1, stub, DIMS, control=control, max_workers=workers)
        assert stub.bodies == [] and control.transport_failures == 0
        assert not control.cancelled.is_set()
    # One worker keeps the caller control: with 31 earlier failures one 503 opens its circuit.
    control = RunControl()
    control.transport_failures = 31
    stub = Script({dim: [Response(503)] for dim in DIMS}, DIMS)
    result = score(world, A1, stub, DIMS, control=control, max_workers=1)
    assert {run.failure for run in result.runs.values()} == {"transport_circuit_open"}
    assert len(stub.bodies) == 1 and control.reason == "transport_circuit_open"


def backoffs(result):
    return {dim: [row.get("backoff_ms") for row in run.stages] for dim, run in result.runs.items()}


# Per dimension: (replies, failure). 4 replies of 503 end the initial stage (3 retries).
MIXED = ([Response(503)] * 2, None), ([], None), ([], None), ([Response(503)] * 4, "transport")
DOWN = tuple(([Response(503)] * 4, "transport") for _ in DIMS)


@pytest.mark.parametrize("order,plan", [(ORDERS[0], MIXED), (ORDERS[1], DOWN)])
def test_retries_and_reordered_completion_equal_the_sequential_run(world, order, plan):
    """The first dimension in order finishes last. jitter="low" gives each retry the low
    end of its delay range: 0 for a 503."""
    script = {dim: replies for dim, (replies, _) in zip(order, plan, strict=True)}
    runs = [score(world, A1, Script(script, order), order, max_workers=w) for w in (1, 4)]
    assert plain(runs[1]) == plain(runs[0])
    assert [run.failure for run in runs[1].runs.values()] == [failure for _, failure in plan]
    rows = [ms for values in backoffs(runs[1]).values() for ms in values]
    assert len(rows) > len(DIMS) and set(rows) == {0}


class Fatal401(Stub):
    """The first dimension in ``order`` gets a 401; the others reply 503 once the 401 has
    stopped the session control. In parallel all 4 first calls are in flight first."""

    def __init__(self, order, made, parallel):
        super().__init__({})
        self.first, self.made = order[0], made
        self.barrier = threading.Barrier(len(DIMS), timeout=10) if parallel else None

    def send(self, body):
        self.bodies.append(body)
        if self.barrier is not None:
            self.barrier.wait()
        if dimension(body) == self.first:
            return Response(401)
        assert self.made[-1].cancelled.wait(5)
        return Response(503)


@pytest.mark.parametrize("order", [ORDERS[0]])
def test_a_fatal_reply_stops_all_4_dimensions_as_in_sequence(world, monkeypatch, order):
    made = []

    def session_control():
        made.append(RunControl())
        return made[-1]

    monkeypatch.setattr(engine_score, "RunControl", session_control)
    outcomes = {}
    for workers in (1, 4):
        stub = Fatal401(order, made, workers > 1)
        result = score(world, A1, stub, order, max_workers=workers)
        outcomes[workers] = [
            (dim, run.answer, run.failure, run.recoverable, result.cells[dim], result.levels[dim])
            for dim, run in result.runs.items()
        ]
        # In sequence the 401 stops the rest; in parallel the 3 calls in flight get no retry.
        assert len(stub.bodies) == (1 if workers == 1 else len(DIMS))
    assert len(made) == 2 and outcomes[4] == outcomes[1]
    assert {failure for _, _, failure, *_ in outcomes[1]} == {"authentication_failed"}


def test_a_seeded_jitter_gives_equal_retry_rows_in_2_completion_orders(world):
    """The Script delays make the dimensions finish in reverse order in one run and in
    dimension order in the other. jitter=None gives each dimension its own Random."""
    script = {dim: [Response(503), Response(503)] for dim in DIMS}
    runs = [
        score(world, A1, Script(script, delays), DIMS, jitter=None, jitter_seed=7, max_workers=w)
        for delays, w in ((DIMS, 4), (DIMS[::-1], 4), (DIMS, 1))
    ]
    assert plain(runs[0]) == plain(runs[1]) == plain(runs[2])
    values = [ms for rows in backoffs(runs[0]).values() for ms in rows[1:]]
    assert len(set(values)) == len(values) == 2 * len(DIMS) and min(values) > 0
    # Another seed, or no seed (OS entropy), gives other delays.
    for seed in (8, None):
        other = score(world, A1, Script(script, DIMS), DIMS, jitter=None, jitter_seed=seed)
        assert backoffs(other) != backoffs(runs[0])


ROUNDED = random.Random(42)


def rounded(low, high):
    """The Codex round 2 jitter: random values rounded down, so 0 on [0, 1)."""
    return int(ROUNDED.uniform(low, high))


def highest(_low, high):
    return high


def test_a_jitter_callable_is_refused_in_parallel_and_used_in_sequence(world):
    for jitter in (min, random.Random(42).uniform, rounded, highest):
        stub = Stub(contents())
        with pytest.raises(ValueError, match="^engine_score_jitter_parallel$"):
            score(world, A1, stub, DIMS, jitter=jitter)
        assert stub.bodies == []
    script = {dim: [Response(503)] for dim in DIMS}
    result = score(world, A1, Script(script, DIMS), DIMS, jitter=highest, max_workers=1)
    assert all(rows[0] == 0 < rows[1] for rows in backoffs(result).values())


@pytest.mark.parametrize("workers,jitter", [
    (1, "high"),
    (1, "LOW"),
    (1, b"low"),
    (1, {"low": min}),
    (4, "high"),
])
def test_a_jitter_that_is_not_an_engine_option_or_a_callable_is_refused(world, jitter, workers):
    stub = Stub(contents())
    with pytest.raises(ValueError, match="^engine_score_jitter_invalid$"):
        score(world, A1, stub, DIMS, jitter=jitter, max_workers=workers)
    assert stub.bodies == []


@pytest.mark.parametrize(
    "jitter,seed", [(None, True), ("low", 7), (min, "7")]
)
def test_a_jitter_seed_needs_jitter_none_and_an_int_or_a_str(world, jitter, seed):
    stub = Stub(contents())
    with pytest.raises(ValueError, match="^engine_score_jitter_seed_invalid$"):
        score(world, A1, stub, DIMS, jitter=jitter, jitter_seed=seed, max_workers=1)
    assert stub.bodies == []
