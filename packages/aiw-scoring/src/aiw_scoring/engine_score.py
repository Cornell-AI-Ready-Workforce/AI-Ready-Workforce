"""Score one session from its platform records with the engine rubric (survey gap G5).

score_session chains prepare_session (render_packet S1, build_context S2), build_messages and the
shared request body builder (S3), run_dimension (S4), then derivation at accept.
Derivation calls validate_evidence and derive_score once on the compiled rubric, so
the base and the draft 13 overlay derive in one call; derive_score applies the L434
level rule. No saved cell is read, so the draft_11 source rule of
engine_saved.score_run does not apply. The rubric is bound to one scenario
(scenario_binding); the caller names the session's scenario, the binding supplies the
facts overlay, and the facts sheet supplies the packet facts label. Errors are fixed
codes without input values. The 4 dimensions run at the same time (max_workers), so one
session takes as long as its slowest dimension; max_workers=1 runs them one by one.
"""

import hashlib
import json
import random
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal, cast

from aiw_scoring.candidates import BUILDERS
from aiw_scoring.engine_cell import projection
from aiw_scoring.engine_context import build_context, deliverable_labels
from aiw_scoring.engine_packet import Packet, SessionRecords, Task1Context, render_packet
from aiw_scoring.engine_request import build_messages
from aiw_scoring.engine_runner import DimensionRequest, RunResult, Transport, run_dimension
from aiw_scoring.evidence_derivation import validate_derivation_facts
from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.hashes import digest
from aiw_scoring.packets import SOURCE_LABEL
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.rubric import DIMENSIONS
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.scoring import derive_score
from aiw_scoring.step_context_contract_v6 import validate_context
from aiw_scoring.step_prompts_v6 import SCORERS
from aiw_scoring.step_scorer_control import RunControl
from aiw_scoring.step_scorer_retry import AttemptBudget


@dataclass(frozen=True)
class SessionScore:
    """One scored session. Each mapping follows the dimension order the caller gave.

    ``cells`` holds the derive_score cell (the engine_cell contract fields) and
    ``levels`` holds level and lower_bound; both are None for a dimension whose
    run did not accept an answer. ``runs`` keeps every RunResult with its call rows.
    ``tier_source`` names the tiers that set the levels (L492): the binding tier source.
    ``facts`` are the effective facts the session scored on; the cards read them.
    """

    session_id: str
    task: int
    packet: Packet
    context: dict
    runs: dict[str, RunResult]
    cells: dict[str, dict | None]
    levels: dict[str, dict | None]
    tier_source: dict
    facts: dict


@dataclass(frozen=True)
class PreparedSession:
    """The packet and context of one session (prepare_session).

    ``packet`` is the rendered packet, ``parsed`` its parse_packet form and ``context``
    the build_context result.
    """

    packet: Packet
    parsed: dict
    context: dict


# L494: the value of the Study 1 cohort ORDER_SEED (study1_rescore_build.ORDER_SEED).
ORDER_SEED = 20261025
# The 4 cohort orders of reference_set.DIMENSION_ORDERS, copied on purpose: the engine
# does not import the reference-set builder. Each dimension holds each position once.
DIMENSION_ORDERS = (
    ("delegation", "description", "diligence", "discernment"),
    ("description", "discernment", "delegation", "diligence"),
    ("discernment", "diligence", "description", "delegation"),
    ("diligence", "delegation", "discernment", "description"),
)


def session_dimension_order(session_id: str) -> tuple[str, ...]:
    """The L494 dimension order of one session: a hash of the session id and ORDER_SEED
    picks one of the 4 cohort orders. Pass it to score_session as dimension_order."""
    if not isinstance(session_id, str) or not session_id:
        raise ValueError("engine_score_session_id_invalid")
    key = hashlib.sha256(f"{ORDER_SEED}:dimension-order:{session_id}".encode()).digest()
    return DIMENSION_ORDERS[int.from_bytes(key[:8], "big") % len(DIMENSION_ORDERS)]


def facts_overlay(binding) -> dict:
    """The facts overlay of the binding's scenario (study1-facts-fields.json for Study 1).

    check_facts refuses an overlay that changes the effective facts the rubric binds.
    """
    return thaw(binding.overlay)


def effective_facts(facts: Mapping, overlay: Mapping) -> dict:
    """Legacy study1_facts with the overlay passed in: overlay fields fill absent keys only.

    Copied on purpose: study1_facts reads the overlay file from the package folder.
    """
    fields = overlay.get(str(facts.get("task")))
    if not isinstance(fields, Mapping):
        raise ValueError("engine_score_facts_scenario_mismatch")
    result = deepcopy(dict(facts))
    for name, value in fields.items():
        result.setdefault(name, value)
    return result


def check_facts(rubric, task: int, facts: Mapping, overlay: Mapping) -> dict:
    """Effective facts for a session task. The scenario check is the rubric facts binding:
    the effective facts hash must equal the binding's effective_sha256 for that task."""
    if type(facts.get("task")) is not int or facts["task"] != task:
        raise ValueError("engine_score_facts_task_mismatch")
    effective = effective_facts(facts, overlay)
    bindings = [row for row in rubric.specification["facts_bindings"] if row["task"] == task]
    sha = digest(json.dumps(effective, sort_keys=True).encode())
    if len(bindings) != 1 or bindings[0]["effective_sha256"] != sha:
        raise ValueError("engine_score_facts_scenario_mismatch")
    return effective


def check_scorer(rubric) -> str:
    """The validation revision shared by the rubric and its candidate converter."""
    requested = (rubric.base or rubric).specification["revision"]
    if requested not in SCORERS:
        raise ValueError("engine_score_scorer_unknown")
    return requested


def derive_cell(rubric, dimension: str, answer: dict, facts: Mapping, context: Mapping) -> dict:
    """Base and overlay derivation of one accepted answer, in one call."""
    data, errors = validate_evidence(rubric, dimension, answer, facts, context)
    if errors:
        raise ValueError("engine_score_validation_refused")
    cell = derive_score(rubric, dimension, data, facts, context)
    # The engine_cell contract: an unclassified cell field fails closed.
    projection(cell, dimension, rubric)
    return cell


def low_bound(low: float, _high: float) -> float:
    """The jitter="low" source: the low end of every retry delay range."""
    return low


def jitter_sources(jitter, jitter_seed, order, max_workers: int) -> dict:
    """The jitter source of each dimension.

    "low" gives every dimension low_bound. None gives each dimension its own
    random.Random, seeded from jitter_seed and the dimension name (OS entropy when
    jitter_seed is None), so the delays of a dimension do not depend on when the other
    dimensions call. A callable serves the dimensions in call order, so only max_workers=1
    accepts it.
    """
    if jitter_seed is not None and (jitter is not None or type(jitter_seed) not in (int, str)):
        raise ValueError("engine_score_jitter_seed_invalid")
    if jitter is None:
        seeds = {dim: None if jitter_seed is None else f"{jitter_seed}:{dim}" for dim in order}
        return {dim: random.Random(seeds[dim]).uniform for dim in order}
    if type(jitter) is str and jitter == "low":
        return dict.fromkeys(order, low_bound)
    if isinstance(jitter, str) or not callable(jitter):
        raise ValueError("engine_score_jitter_invalid")
    if max_workers > 1:
        raise ValueError("engine_score_jitter_parallel")
    return dict.fromkeys(order, jitter)


def run_parallel(run: Callable[[str], RunResult], order, max_workers: int) -> dict[str, Future]:
    """Run every dimension; return when all have finished, so no call outlives score_session."""
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {dim: pool.submit(run, dim) for dim in order}
    return futures


def prepare_session(
    records: SessionRecords,
    *,
    rubric,
    effective: Mapping,
    dimension_order: Sequence[str],
    task1: Task1Context | None = None,
) -> PreparedSession:
    """The packet and context of one session, with no model call and no check of its own.

    ``effective`` are the session task's effective facts (check_facts); ``dimension_order``
    names the packet header order. score_session, final_reads, the local run plan and the
    browser evidence readback all call it, so each reads the same packet bytes; each keeps
    its own checks around the call.
    """
    binding = rubric.binding
    packet = render_packet(
        records,
        dimension_order=", ".join(name.capitalize() for name in dimension_order),
        facts_label=effective["version"],
        task1=task1,
        source_label=binding.specification.get("primary_source_label", SOURCE_LABEL),
        protected_facts=cast(dict, effective),
    )
    context = build_context(
        packet.text, cast(dict, effective), timing=True, spec=rubric,
        deliverable_labels=deliverable_labels(records), records=records,
    )
    return PreparedSession(packet, parse_packet(packet.text), context)


def score_session(
    records: SessionRecords,
    *,
    facts: Mapping,
    rubric,
    scenario_id: str,
    transport: Transport,
    model: str,
    reasoning_effort: str,
    dimension_order: Sequence[str],
    task1: Task1Context | None = None,
    sleep: Callable[[float], object],
    jitter: Callable[[float, float], float] | Literal["low"] | None = None,
    jitter_seed: int | str | None = None,
    budget: Mapping[str, AttemptBudget] | None,
    control: RunControl | None,
    max_workers: int = 4,
    observe_call: Callable[[str, str, str], None] | None = None,
    prepared: PreparedSession | None = None,
    dimensions: Collection[str] = DIMENSIONS,
    restored: Mapping[str, dict] | None = None,
    on_validated: Callable[[str, dict], None] | None = None,
) -> SessionScore:
    """Score the dimensions of one session behind one transport: the 4, or a unit's subset (L760).

    ``facts`` is the session task's facts sheet; its ``version`` is the packet facts
    label. ``rubric`` is bound to the session's scenario (load_rubric or
    load_package_rubric with a binding); the binding supplies the facts overlay.
    ``scenario_id`` is the session's scenario, as the caller records it; the session
    records do not name it. It must equal the binding scenario_id. A Task-1-only binding
    (L500) refuses a session of another task and a ``task1`` context.
    ``dimensions`` names the dimensions to score: the 4 by default, or a scoring unit's
    subset of them (L760). A dimension it leaves out gets no model call and no mapping entry.
    ``dimension_order`` names those dimensions, each once, in packet header order
    (session_dimension_order for a new session, without the dimensions left out).
    ``budget`` maps a dimension to the AttemptBudget a recovery pass passes back. The cells
    share ``control``; without one they share a new RunControl, so a fatal 401, 403 or TLS
    reply stops every later call.

    ``jitter`` is "low", None or a callable (see jitter_sources); ``jitter_seed`` seeds
    jitter=None.

    ``observe_call`` receives dimension, stage and nonce before each send; its errors propagate.

    ``max_workers`` dimensions run at the same time, one thread each, so ``transport``
    and ``sleep`` are used from several threads at once and must be thread-safe. With
    max_workers > 1, ``control`` must be None and the session makes its own RunControl:
    a caller control could be shared with other sessions, whose attempts would change
    its circuit counter. ``jitter`` must then be "low" or None. In one session the 4
    budgets allow at most 24 attempts, so the circuit of a new RunControl (32 failed
    attempts) cannot open in either mode. The result equals that of max_workers=1, the
    sequential loop, when a reply depends only on its body and the earlier calls of its
    dimension, and ``sleep`` only waits (its return value is not used). Derivation runs
    in dimension order after every run has finished, so the mappings, the cells and the
    raised error are those of the sequential loop: the first error in dimension order, a
    run before its derivation. Each dimension needs its own budget object. A fatal reply
    stops only the calls that start after it, so after a fatal reply the runs can differ
    from max_workers=1.
    """
    order, scored = list(dimension_order), list(dimensions)
    if (not scored or len(scored) != len(set(scored)) or not set(scored) <= set(DIMENSIONS)
            or len(order) != len(scored) or set(order) != set(scored)):
        raise ValueError("engine_score_dimension_order")
    if type(max_workers) is not int or max_workers < 1:
        raise ValueError("engine_score_max_workers_invalid")
    budgets = budget or {}
    shared = [id(budgets[dim]) for dim in order if budgets.get(dim) is not None]
    if max_workers > 1 and len(set(shared)) != len(shared):
        raise ValueError("engine_score_budget_shared")
    if max_workers > 1 and control is not None:
        raise ValueError("engine_score_control_parallel")
    jitters = jitter_sources(jitter, jitter_seed, order, max_workers)
    binding = rubric.binding
    if binding is None:
        raise ValueError("engine_score_binding_required")
    if scenario_id != binding.specification["scenario_id"]:
        raise ValueError("engine_score_session_scenario_mismatch")
    # L500: a Task-1-only binding scores a Task 1 session with no Task 1 context.
    if {row["task"] for row in binding.specification["facts"]} == {1}:
        if records.task != 1:
            raise ValueError("engine_score_task1_only_binding_task")
        if task1 is not None:
            raise ValueError("engine_score_task1_only_binding_context")
    effective = check_facts(rubric, records.task, facts, facts_overlay(binding))
    facts_label = effective.get("version")
    if not isinstance(facts_label, str) or not facts_label:
        raise ValueError("engine_score_facts_label_invalid")
    if records.task == 2 and task1 is None:
        raise ValueError("engine_score_task2_requires_task1")
    scorer = check_scorer(rubric)
    validate_derivation_facts(rubric, effective)
    prepared = prepared or prepare_session(
        records, rubric=rubric, effective=effective, dimension_order=order, task1=task1
    )
    packet, context = prepared.packet, prepared.context
    validate_context(records.session_id, context, effective, scorer=scorer)
    package = generate_prompts(rubric, effective)
    schemas = package.schemas
    control = RunControl() if control is None else control
    accepted_cells: dict[str, dict] = dict(restored or {})
    if accepted_cells.keys() - set(order):
        raise ValueError("engine_score_restored_dimension_invalid")

    def run(dim):
        candidates = (BUILDERS[package.builder](prepared.parsed["trace"])
                      if dim in package.wires else None)
        request = DimensionRequest(dim, model, reasoning_effort, effective, context, scorer,
                                   candidates=candidates, rubric=rubric)
        messages = build_messages(rubric, dim, effective, packet.text)
        result = run_dimension(
            request,
            messages,
            schemas[dim],
            transport,
            sleep=sleep,
            jitter=jitters[dim],
            budget=budgets.get(dim),
            control=control,
            observe_call=observe_call,
            wire=package.wires.get(dim),
        )
        if on_validated is not None and result.answer is not None:
            cell = derive_cell(rubric, dim, result.answer, effective, context)
            on_validated(dim, cell)
            accepted_cells[dim] = cell
        return result

    pending = [dim for dim in order if dim not in accepted_cells]
    futures = None if max_workers == 1 else run_parallel(run, pending, max_workers)
    runs: dict[str, RunResult] = {}
    cells: dict[str, dict | None] = {}
    levels: dict[str, dict | None] = {}
    for dim in order:
        if dim in accepted_cells:
            cell = accepted_cells[dim]
            cells[dim] = cell
            levels[dim] = dict(level=cell["level"], lower_bound=cell["lower_bound"])
            if dim in (restored or {}):
                continue
        runs[dim] = run(dim) if futures is None else futures[dim].result()
        if dim in accepted_cells:
            cell = accepted_cells[dim]
            cells[dim] = cell
            levels[dim] = dict(level=cell["level"], lower_bound=cell["lower_bound"])
            continue
        cells[dim] = levels[dim] = None
        answer = runs[dim].answer
        if answer is not None:
            cell = derive_cell(rubric, dim, answer, effective, context)
            cells[dim] = cell
            levels[dim] = dict(level=cell["level"], lower_bound=cell["lower_bound"])
    tier_source = thaw(binding.specification["tier_source"])
    return SessionScore(
        records.session_id, records.task, packet, context, runs, cells, levels, tier_source,
        effective,
    )
