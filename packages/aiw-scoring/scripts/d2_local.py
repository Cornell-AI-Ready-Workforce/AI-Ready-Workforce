"""Compare Recovery Day Description or Delegation scoring units."""

import argparse
import json
import os
import random
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from threading import Lock
from typing import Any

from d2_arms import (
    begin_retry,
    begin_run,
    comparison_for,
    delegation_sample,
    source_receipt,
    units,
)
from d2_evidence import (
    RecordedTransport,
    UnfinishedSend,
    private_dir,
    read_json,
    request_hashes,
    unfinished_sends,
    write_json,
)
from scripts.build_recovery_day_unit import RUBRIC as RUBRIC

from aiw_scoring.archive import Snapshot, SnapshotError
from aiw_scoring.engine_api import (
    Transport,
    check_facts,
    compile_unit,
    facts_overlay,
    prepare_session,
)
from aiw_scoring.engine_litellm import LiteLLMTransport
from aiw_scoring.engine_local_run import MODEL, check_scorer, plan_local
from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.engine_rerun import RerunRefusal
from aiw_scoring.engine_runner import DimensionRequest, run_dimension
from aiw_scoring.engine_score import derive_cell
from aiw_scoring.hashes import digest
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.saved_inputs import safe_path, safe_refusal_code
from aiw_scoring.scorer_execution import cancellation_signals
from aiw_scoring.step_scorer_control import RunControl
from aiw_scoring.step_scorer_io import outside_git
from aiw_scoring.step_scorer_log import run_lock
from aiw_scoring.step_scorer_prepare import ENV_NAMES, credentials
from aiw_scoring.step_scorer_start import preflight

SNAPSHOT_ENV = "AIW_D2_SNAPSHOT"
SEED = 20261112
SKIPPED = ("delegation", "discernment", "diligence")
DIMENSIONS = ("description", *SKIPPED)
ARMS = ("score-cut", "library-cut")
PASSES = {"A": "score-cut", "B": "score-cut", "library-cut": "library-cut"}
REMOVED = {"des_3", "des_11"}


def bodies(rubric: Any, value: dict) -> dict:
    facts = value["facts"]
    packet = value["packet"]
    return {
        dim: build_request(
            rubric,
            dim,
            build_messages(rubric, dim, facts, packet),
            facts=facts,
            model=MODEL,
            reasoning_effort="high",
            nonce="d2",
        )
        for dim in DIMENSIONS
    }


def input_hashes(resolved: dict, inputs: dict) -> dict:
    return {
        arm: {
            dim: request_hashes(body)
            for dim, body in bodies(resolved[arm].rubric, inputs["arms"][arm]).items()
        }
        for arm in ARMS
    }


def paired_sample(snapshot: Snapshot, people: int, seed: int) -> list[str]:
    if people < 1:
        raise ValueError("people_must_be_positive")
    scored = {row["session_id"] for row in snapshot.iter_records("derived", "scores")}
    pairs: dict[str, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
    for row in snapshot.iter_records("raw", "participants"):
        if (
            not row["is_preview"]
            and row["session_id"] in scored
            and row.get("attempt_group_id")
            and row.get("attempt_index") in (1, 2)
        ):
            pairs[row["attempt_group_id"]][row["attempt_index"]].append(row["session_id"])
    eligible = sorted(
        person for person, tasks in pairs.items() if all(len(tasks[t]) == 1 for t in (1, 2))
    )
    if len(eligible) < people:
        raise ValueError("not_enough_paired_people")
    chosen = random.Random(seed).sample(eligible, people)
    return [pairs[person][task][0] for person in chosen for task in (1, 2)]


def local_plans(out: Path, snapshot: Path, selected: list[str], refused: dict):
    """Load engine inputs and retain each refused session in the fixed sample."""
    try:
        yield plan_local(out, snapshot, selected)
    except (ValueError, RerunRefusal, SnapshotError) as exc:
        if len(selected) == 1:
            refused[selected[0]] = safe_refusal_code(exc)
        else:
            # Bisect to isolate refused sessions without replacing the chosen sample.
            middle = len(selected) // 2
            yield from local_plans(out, snapshot, selected[:middle], refused)
            yield from local_plans(out, snapshot, selected[middle:], refused)


def plan(snapshot_dir: Path, out: Path, *, people: int = 40,
         comparison: str = "description", exclude_locked: Path | None = None) -> dict:
    """Freeze the sample, engine inputs and complete request hashes without sending."""
    snapshot_dir = safe_path(snapshot_dir.expanduser().absolute())
    out = outside_git(safe_path(out.expanduser().absolute()))
    if (out / "manifest.json").exists():
        raise ValueError("plan_already_exists")
    snapshot = Snapshot(snapshot_dir)
    snapshot.verify()
    config = comparison_for(comparison)
    unit_data = units() if comparison == "description" else units(comparison)
    locked_counts: dict = {}
    if comparison == "description":
        if exclude_locked is not None:
            raise ValueError("exclude_locked_requires_delegation")
        chosen = paired_sample(snapshot, people, SEED)
    else:
        chosen, locked_counts = delegation_sample(
            snapshot, people, SEED, exclude_locked, paired_sample
        )
    resolved = {arm: compile_unit(**unit_data[arm]) for arm in ARMS}
    manifest: dict[str, Any] = dict(
        seed=SEED,
        chosen=chosen,
        model=MODEL,
        effort="high",
        code=source_receipt(),
        snapshot=snapshot.digests(),
        units=unit_data,
        sessions={},
        refused={},
    )
    if comparison == "delegation":
        manifest["comparison"] = comparison
    library = resolved["library-cut"].rubric.specification
    manifest["items"] = {
        row["id"]: row["source"] for row in library["items"] if row["dimension"] == config.dimension
    }
    manifest["gates"] = [row["id"] for row in library["gates"]
                         if row["dimension"] == config.dimension]
    score_unit = unit_data["score-cut"]
    rubric_path, binding_path = score_unit["rubric"], score_unit["binding"]
    score_document = json.loads(score_unit["files"][rubric_path])
    score_document.pop("exclude_items")
    # Exclusion removes scoring rows, so read their sources before that selection.
    source_files = {**score_unit["files"], rubric_path: json.dumps(score_document)}
    score_spec = compile_unit(source_files, rubric_path, binding_path).rubric.specification
    manifest["removed_fields"] = [
        row["source"] for row in score_spec["items"] if row["id"] in config.removed
    ]
    if len(manifest["removed_fields"]) != len(config.removed):
        raise ValueError("removed_fields_incomplete")
    private_dir(out)
    for local in local_plans(out, snapshot_dir, chosen, manifest["refused"]):
        for sid, (records, task1) in local.inputs.items():
            inputs: dict[str, Any] = {"arms": {}}
            try:
                for arm, binding in resolved.items():
                    facts = check_facts(
                        binding.rubric,
                        records.task,
                        binding.facts[records.task],
                        facts_overlay(binding.binding),
                    )
                    prepared = prepare_session(
                        records,
                        rubric=binding.rubric,
                        effective=facts,
                        dimension_order=local.config["dimension_orders"][sid],
                        task1=task1,
                    )
                    inputs["arms"][arm] = dict(
                        facts=facts,
                        context=prepared.context,
                        packet=prepared.packet.text,
                    )
                hashes = input_hashes(resolved, inputs)
                different = [dim for dim in config.skipped
                             if hashes[ARMS[0]][dim] != hashes[ARMS[1]][dim]]
                if different:
                    manifest["refused"][sid] = f"non_{comparison}_request_differs:" + ",".join(
                        different
                    )
                    continue
                manifest["sessions"][sid] = dict(
                    inputs=inputs, hashes=hashes, input_sha256=digest(json.dumps(inputs).encode())
                )
            except (ValueError, RerunRefusal) as exc:
                manifest["refused"][sid] = safe_refusal_code(exc)

    count = len(manifest["sessions"])
    manifest["counts"] = dict(
        chosen_people=people,
        chosen_sessions=len(chosen),
        accepted_sessions=count,
        refused_sessions=len(manifest["refused"]),
        requests_per_dimension={dim: count * 2 for dim in DIMENSIONS},
        equal_dimensions=len(SKIPPED) if count else 0,
        equal_session_dimensions=count * len(SKIPPED),
        initial_description_calls=count * len(PASSES),
        non_description_calls=0,
    )
    if comparison == "delegation":
        del manifest["counts"]["initial_description_calls"]
        del manifest["counts"]["non_description_calls"]
        manifest["counts"].update(initial_delegation_calls=count * len(PASSES),
                                  non_delegation_calls=0, **locked_counts)
    write_json(out / "manifest.json", manifest)
    return manifest["counts"]


def load_manifest(out: Path) -> dict:
    outside_git(safe_path(out.absolute()))
    manifest = read_json(out / "manifest.json")
    comparison = manifest.get("comparison", "description")
    config = comparison_for(comparison)
    if manifest["code"] != source_receipt():
        raise ValueError("plan_source_changed")

    resolved = {arm: compile_unit(**unit) for arm, unit in manifest["units"].items()}
    for session in manifest["sessions"].values():
        if digest(json.dumps(session["inputs"]).encode()) != session["input_sha256"]:
            raise ValueError("input_hash_mismatch")
        hashes = input_hashes(resolved, session["inputs"])
        if hashes != session["hashes"]:
            raise ValueError("request_hash_mismatch")
        if any(hashes[ARMS[0]][dim] != hashes[ARMS[1]][dim] for dim in config.skipped):
            raise ValueError(f"non_{comparison}_request_differs")
    return manifest


def run(
    out: Path,
    *,
    transport: Transport,
    binding: dict | None = None,
    max_workers: int = 128,
) -> dict:
    """Score concurrent session/pass tasks with one control and one engine recovery."""
    if max_workers < 1:
        raise ValueError("max_workers_must_be_positive")
    manifest = load_manifest(out)
    delegation = manifest.get("comparison") == "delegation"
    dimension = comparison_for(manifest.get("comparison", "description")).dimension
    with run_lock(out):
        unfinished_sends(out)
        identity = binding or {"mode": "fixture"}
        path = out / "binding.json"
        if path.exists() and read_json(path) != identity:
            raise ValueError("gateway_binding_changed")
        write_json(path, identity)

        resolved = {arm: compile_unit(**value) for arm, value in manifest["units"].items()}
        control = RunControl()
        lock = Lock()
        counts = dict(done=0, failed=0, stopped=0, pending=0, finished=0, cached=0)
        jobs = []
        retry_allowed = begin_run(out) if delegation else False
        for sid in manifest["sessions"]:
            for name in PASSES:
                target = out / "results" / sid / f"{name}.json"
                if target.exists():
                    cell = read_json(target)["cell"]
                    if delegation and cell is None and retry_allowed:
                        jobs.append((sid, name))
                        continue
                    counts["done" if cell is not None else "failed"] += 1
                    counts["cached"] += 1
                else:
                    if delegation and not retry_allowed:
                        raise ValueError("delegation_run_limit_reached")
                    jobs.append((sid, name))
        counts["pending"] = len(jobs)

        def score(sid: str, name: str) -> None:
            if control.cancelled.is_set():
                return
            arm = PASSES[name]
            value = manifest["sessions"][sid]["inputs"]["arms"][arm]
            rubric = resolved[arm].rubric
            earlier = begin_retry(out, sid, name) if delegation else []
            request = DimensionRequest(
                dimension, MODEL, "high", value["facts"], value["context"], check_scorer(rubric),
                rubric=rubric,
            )
            body = bodies(rubric, value)[dimension]
            wire = RecordedTransport(out / "calls" / sid / name, transport)
            schema = generate_prompts(rubric, value["facts"]).schemas[dimension]
            try:
                result = run_dimension(
                    request, body["messages"], schema, wire,
                    sleep=control.cancelled.wait, control=control,
                )

                stages = list(result.stages)
                if result.answer is None and result.recoverable and not control.cancelled.is_set():
                    result = run_dimension(
                        request, body["messages"], schema, wire,
                        sleep=control.cancelled.wait, control=control, budget=result.budget,
                    )
                    stages.extend(result.stages)

                cell = None
                extra = dict(earlier_failed_tries=len(earlier), earlier_failure_codes=earlier
                             ) if delegation else {}
                failure = result.failure
                judge_result = result.answer is not None or (
                    failure in {"invalid_answer", "invalid_response", "attempt_budget_exhausted"}
                    and bool(stages) and stages[-1].get("validation") == "failed"
                )
                if result.answer is not None:
                    judge_result = True
                    try:
                        cell = derive_cell(
                            rubric, dimension, result.answer, value["facts"], value["context"]
                        )
                        if delegation and name in ("A", "B"):
                            extra["cell_full"] = derive_cell(
                                resolved["full"].rubric, dimension, result.answer,
                                value["facts"], value["context"],
                            )
                    except ValueError as exc:
                        failure = safe_refusal_code(exc)
                        if delegation:
                            cell = None

                if judge_result:
                    target = out / "results" / sid / f"{name}.json"
                    write_json(target, dict(cell=cell, failure=failure, stages=stages, **extra))
                    outcome = "done" if cell is not None else "failed"
                else:
                    if not wire.root.exists():
                        return
                    sent = [stage for stage in stages if "call_ms" in stage]
                    # Preserve judge replies for replay; transport failures must start fresh.
                    if sent and len(sent) == wire.cursor and all(
                        stage.get("validation") in {"failed", "passed"} for stage in sent
                    ):
                        write_json(wire.root / "replay.json", {"calls": wire.cursor})
                    number = 1
                    destination = wire.root.with_name(f"{name}.stopped-{number}")
                    while destination.exists():
                        number += 1
                        destination = wire.root.with_name(f"{name}.stopped-{number}")
                    wire.root.rename(destination)
                    outcome = "stopped"

                with lock:
                    counts[outcome] += 1
                    counts["pending"] -= 1
                    counts["finished"] += int(outcome != "stopped")
                    print(json.dumps({key: counts[key] for key in
                                      ("done", "failed", "stopped", "pending")}), flush=True)
            except BaseException:
                control.stop("code_failure")
                raise

        with cancellation_signals(control.cancelled):
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                try:
                    futures = [pool.submit(score, sid, name) for sid, name in jobs]
                    for future in as_completed(futures):
                        future.result()
                except BaseException:
                    control.stop("cancelled")
                    raise
        return {**counts, "stop_code": control.reason if control.cancelled.is_set() else None}


def main() -> int:
    # Import here because d2_report imports this module.
    from d2_report import report

    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "run", "report"):
        command = commands.add_parser(name)
        command.add_argument("--out", type=Path, required=True)
        if name == "plan":
            command.add_argument(
                "--snapshot", type=Path, help=f"Snapshot path (or set {SNAPSHOT_ENV})"
            )
            command.add_argument("--people", type=int, default=40)
            command.add_argument("--comparison", choices=("description", "delegation"),
                                 default="description")
            command.add_argument("--exclude-locked", type=Path)
        if name == "run":
            command.add_argument("--env-file", type=Path, required=True)
            command.add_argument("--max-workers", type=int, default=128)
    args = parser.parse_args()
    try:
        if args.command == "plan":
            snapshot = args.snapshot or os.getenv(SNAPSHOT_ENV)
            if not snapshot:
                parser.error(f"plan requires --snapshot or {SNAPSHOT_ENV}")
            summary = plan(Path(snapshot), args.out, people=args.people,
                           comparison=args.comparison, exclude_locked=args.exclude_locked)
        elif args.command == "report":
            summary = report(args.out)["summary"]
        else:
            load_manifest(args.out)
            unfinished_sends(args.out)
            if any(name in os.environ for name in ENV_NAMES):
                raise ValueError("credentials_environment_set")
            base, key = credentials(args.env_file)
            transport = LiteLLMTransport(base, key, preflight(base, key, MODEL))
            summary = run(
                args.out,
                transport=transport,
                max_workers=args.max_workers,
                binding=dict(
                    mode="litellm",
                    base_sha256=digest(base.encode()),
                    key_sha256=digest(key.encode()),
                ),
            )
        print(json.dumps(summary))
        retry = args.command == "run" and load_manifest(args.out).get("comparison") == "delegation"
        return 2 if (summary.get("stop_code") or summary.get("stopped", 0) > 0
                     or retry and summary.get("failed", 0) > 0) else 0
    except UnfinishedSend as exc:
        print(json.dumps({"refused": "unfinished_send_requires_review",
                          "reservations": len(exc.folders), "call_folders": exc.folders}),
              file=sys.stderr)
        return 4
    except Exception as exc:
        print(json.dumps({"refused": safe_refusal_code(exc, type(exc).__name__)}), file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
