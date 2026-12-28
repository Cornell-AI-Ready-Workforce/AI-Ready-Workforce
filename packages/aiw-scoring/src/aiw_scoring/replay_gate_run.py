"""Verify the private Study 1 requests, then replay one fixed sample through the lab judge."""

import csv
import io
import json
import os
import random
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from aiw_scoring.engine_litellm import LiteLLMTransport
from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.engine_rerun import Plan
from aiw_scoring.engine_rerun_run import Journal
from aiw_scoring.engine_rerun_sources import plan_sources
from aiw_scoring.engine_runner import DimensionRequest, run_dimension
from aiw_scoring.engine_score import derive_cell
from aiw_scoring.hashes import digest
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.replay_gate import COLUMNS, ReplayGateRefusal, _baseline, compare
from aiw_scoring.rubric import DIMENSIONS, SCHEMAS
from aiw_scoring.saved_inputs import pinned_bytes, pinned_json, safe_path
from aiw_scoring.score_versions_build import write_file
from aiw_scoring.scorer_execution import cancellation_signals
from aiw_scoring.step_scorer_control import RunControl
from aiw_scoring.step_scorer_io import outside_git, read_sessions, write_json
from aiw_scoring.step_scorer_log import repair_tail, run_lock
from aiw_scoring.step_scorer_prepare import ENV_NAMES, credentials
from aiw_scoring.step_scorer_start import preflight, provenance

WORKERS = 128
FAILURE_LIMIT = 20


@dataclass(frozen=True)
class Replay:
    plan: Plan
    messages: dict
    manifest: dict
    credentials_dir: Path


def lab_paths(lab, baseline):
    path = baseline / "replay-paths.json"
    try:
        values = json.loads(safe_path(path).read_bytes())
        paths = {}
        for name in (
            "source_run",
            "additional_run",
            "official_run",
            "reliability_run",
            "routing_run",
            "credentials_dir",
        ):
            relative = Path(values[name])
            if not relative.parts or relative.is_absolute() or ".." in relative.parts:
                raise ValueError
            paths[name] = safe_path(lab / relative)
        return paths
    except FileNotFoundError:
        raise ReplayGateRefusal("replay_gate_paths_missing: replay-paths.json") from None
    except ValueError, KeyError, TypeError:
        raise ReplayGateRefusal("replay_gate_paths_invalid: replay-paths.json") from None


def verify_requests(plan, messages, second_pass):
    """The saved hashes use the official model before routing and an empty nonce."""
    config = plan.config
    for (session, dim), message in messages.items():
        request = build_request(
            plan.spec,
            dim,
            message,
            facts=plan.facts[config["tasks"][session]],
            model=config["model"],
            reasoning_effort=config["reasoning_effort"],
            nonce="",
        )
        actual = digest(json.dumps(request).encode())
        if dim == "discernment":
            expected = config["sha256"]["discernment_requests"][session]
            if actual != second_pass[session]:
                raise ReplayGateRefusal("replay_gate_second_request_hash_mismatch")
        else:
            expected = config["kept_requests"][session][dim]["sha256"]
        if actual != expected:
            raise ReplayGateRefusal("replay_gate_request_hash_mismatch")


def fixed_sessions(config):
    tasks = config["tasks"]
    selected = set()
    for task in (1, 2):
        group = [s for s in config["sessions"] if tasks[s] == task]
        group.sort(key=lambda s: digest(("sim-gate-v1:" + s).encode()))
        selected.update(group[:80])
    if len(selected) != 160:
        raise ReplayGateRefusal("replay_gate_sample_incomplete")
    return selected


def prepare(lab, baseline):
    """Rebuild all source hashes. Retain messages only for the 80 sessions per task."""
    paths = lab_paths(lab, baseline)
    root = paths["source_run"].parent
    refresh = paths["official_run"].parent
    saved = json.loads((paths["reliability_run"] / "manifest.json").read_bytes())
    config = pinned_json(paths["official_run"] / "config.json", saved["source"])
    hydrogen = json.loads((paths["routing_run"] / "config.json").read_bytes())
    if (
        hydrogen["model"] != saved["models"]["hydrogen"]
        or hydrogen["base_url_sha256"] != saved["gateway"]
        or hydrogen["reasoning_effort"] != saved["effort"]
        or config["reasoning_effort"] != saved["effort"]
    ):
        raise ReplayGateRefusal("replay_gate_route_mismatch")

    sessions = read_sessions(root / "sessions.txt")
    receipt = json.loads((refresh / "official_levels.csv.receipt.json").read_bytes())
    official = pinned_bytes(refresh / "official_levels.csv", receipt["sha256"])
    rows = csv.DictReader(io.StringIO(official.decode()))
    if len(sessions) != 466 or {(row["session_id"], row["dimension"]) for row in rows} != {
        (s, dim) for s in sessions for dim in DIMENSIONS
    }:
        raise ReplayGateRefusal("replay_gate_official_cells_differ")
    _, tables, hashes, settings = _baseline(baseline)
    selected = fixed_sessions(config)
    if {s for s, _ in next(iter(tables.values()))} != selected:
        raise ReplayGateRefusal("replay_gate_baseline_sample_mismatch")

    packets = root / "packets"
    plan = plan_sources(
        root,
        paths["source_run"].name,
        SCHEMAS / "study1-draft15.json",
        sessions=sessions,
        packets=packets,
        dimension="discernment",
        additional=[paths["additional_run"] / "config.json"],
    )
    for field in (
        "model",
        "reasoning_effort",
        "kept_requests",
        "sha256",
        "sessions",
        "tasks",
        "ai_failure_context",
        "rubric",
        "scorer",
    ):
        if plan.config[field] != config[field]:
            raise ReplayGateRefusal(f"replay_gate_source_mismatch: {field}")

    messages = {}
    for session in sessions:
        packet = safe_path(packets / session / "packet.md").read_bytes().decode()
        facts = plan.facts[config["tasks"][session]]
        cells = {
            (session, dim): build_messages(plan.spec, dim, facts, packet) for dim in DIMENSIONS
        }
        verify_requests(plan, cells, hydrogen["sha256"]["discernment_requests"])
        if session in selected:
            messages.update(cells)
    print(
        f"Verified {len(sessions) * len(DIMENSIONS)} official requests and "
        f"{len(sessions)} pre-routing Discernment hashes.",
        flush=True,
    )
    manifest = dict(
        code=provenance(),
        source=saved["source"],
        rubric=plan.spec.sha256,
        model=hydrogen["model"],
        reasoning_effort=hydrogen["reasoning_effort"],
        gateway=saved["gateway"],
        tables=hashes,
        settings_sha256=settings,
    )
    return Replay(plan, messages, manifest, paths["credentials_dir"])


def transport(credentials_dir, manifest):
    if any(name in os.environ for name in ENV_NAMES):
        raise ReplayGateRefusal("replay_gate_lab_environment_override")
    base, key = credentials(credentials_dir / ".env")
    if digest(base.encode()) != manifest["gateway"]:
        raise ReplayGateRefusal("replay_gate_gateway_mismatch")
    return LiteLLMTransport(base, key, preflight(base, key, manifest["model"]))


def run_batch(pairs, score, control, accepted_before=0):
    """Stop queued work in the worker that sees the twentieth failed cell."""
    accepted, failures = accepted_before, 0

    def one(pair):
        nonlocal accepted, failures
        if control.cancelled.is_set():
            return
        try:
            success = score(pair)
        except Exception:
            control.stop("code_failure")
            raise
        with control.lock:
            if success:
                accepted += 1
            else:
                failures += 1
                if failures >= FAILURE_LIMIT and not control.cancelled.is_set():
                    control.stop("failure_limit")
            completed = accepted + failures
            if completed % 100 == 0:
                print(
                    f"Completed {completed} cells ({accepted} accepted, {failures} failed).",
                    flush=True,
                )

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for _ in pool.map(one, pairs):
            pass
    if control.cancelled.is_set():
        raise ReplayGateRefusal(f"replay_gate_stopped: {control.reason}")
    if failures:
        raise ReplayGateRefusal(f"replay_gate_incomplete: {failures} failed cells")
    return accepted


def judge_pending(replay, out, pending):
    plan, meta = replay.plan, replay.manifest
    packages = {task: generate_prompts(plan.spec, facts) for task, facts in plan.facts.items()}
    journal = Journal(safe_path(out / "calls.jsonl"), "litellm")
    gateway = transport(replay.credentials_dir, meta)
    control = RunControl()

    def score(pair):
        session, dim = pair
        task = plan.config["tasks"][session]
        package = packages[task]
        facts = plan.facts[task]
        context = plan.config["ai_failure_context"][session]
        request = DimensionRequest(
            dim,
            meta["model"],
            meta["reasoning_effort"],
            facts,
            context,
            plan.config["scorer"],
            rubric=plan.spec,
            candidates=plan.tables[session] if dim == "discernment" else None,
        )
        budget = None

        # The engine reports acceptance before it returns the answer to persist.
        def record(row):
            if row["result"] != "accepted":
                journal.write(session, row, recovery)

        for recovery in (False, True):
            result = run_dimension(
                request,
                replay.messages[pair],
                package.schemas[dim],
                gateway,
                sleep=control.cancelled.wait,
                control=control,
                wire=package.wires.get(dim),
                budget=budget,
                record=record,
            )
            if result.answer is not None:
                cell = derive_cell(plan.spec, dim, result.answer, facts, context)
                if cell["level"] not in range(1, 6):
                    raise ReplayGateRefusal("replay_gate_invalid_level")
                write_json(
                    out / f"{session}.{dim}.json",
                    dict(
                        level=cell["level"],
                        lower_bound=cell["lower_bound"],
                        cell=cell,
                        answer=result.answer,
                        nonce=result.stages[-1]["nonce"],
                    ),
                )
                journal.write(session, result.stages[-1], recovery)
                return True
            if not result.recoverable:
                break
            budget = result.budget
        return False

    # Keep the same pilot on resume so a failed pilot cannot open the full pool.
    order = list(replay.messages)
    random.Random("replay-gate").shuffle(order)
    pilot = [next(pair for pair in order if pair[1] == dim) for dim in DIMENSIONS]
    accepted = 0
    with cancellation_signals(control.cancelled):
        for batch in (pilot, [pair for pair in order if pair not in pilot]):
            todo = [pair for pair in batch if pair in pending]
            if todo:
                print(f"Judging {len(todo)} cells.", flush=True)
                accepted = run_batch(todo, score, control, accepted)


def saved_levels(plan, files, journal):
    accepted = {}
    if journal.exists():
        for line in journal.read_bytes().splitlines():
            row = json.loads(line)
            if row["result"] == "accepted":
                pair = row["session"], row["dimension"]
                if pair in accepted or not row.get("nonce"):
                    raise ReplayGateRefusal("replay_gate_evidence_mismatch")
                accepted[pair] = row["nonce"]
    if accepted.keys() != {pair for pair, path in files.items() if path.exists()}:
        raise ReplayGateRefusal("replay_gate_evidence_mismatch")
    return {pair: saved_level(plan, *pair, files[pair], nonce) for pair, nonce in accepted.items()}


def saved_level(plan, session, dim, path, nonce):
    saved = json.loads(path.read_bytes())
    if saved.get("nonce") != nonce:
        raise ReplayGateRefusal("replay_gate_evidence_mismatch")
    task = plan.config["tasks"][session]
    cell = derive_cell(
        plan.spec,
        dim,
        saved["answer"],
        plan.facts[task],
        plan.config["ai_failure_context"][session],
    )
    if saved["level"] != cell["level"]:
        raise ReplayGateRefusal("replay_gate_saved_level_mismatch")
    return cell["level"]


def execute(replay, baseline, out):
    """Resume only the same run. An incomplete run never publishes a verdict."""
    try:
        out = safe_path(outside_git(out))
    except ValueError:
        raise ReplayGateRefusal("replay_gate_unsafe_output") from None
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    with run_lock(out):
        manifest = safe_path(out / "manifest.json")
        if manifest.exists():
            if json.loads(manifest.read_bytes()) != replay.manifest:
                raise ReplayGateRefusal("replay_gate_manifest_mismatch")
        else:
            if any(path.name != ".run.lock" for path in out.iterdir()):
                raise ReplayGateRefusal("replay_gate_manifest_missing")
            write_json(manifest, replay.manifest)
        receipt_path = safe_path(out / "receipt.json")
        if receipt_path.exists():
            raise ReplayGateRefusal("replay_gate_already_finished")
        files = {(s, dim): safe_path(out / f"{s}.{dim}.json") for s, dim in replay.messages}
        journal = safe_path(out / "calls.jsonl")
        repair_tail(journal)
        levels = saved_levels(replay.plan, files, journal)
        pending = files.keys() - levels.keys()
        if pending:
            judge_pending(replay, out, pending)
            levels = saved_levels(replay.plan, files, journal)
            if levels.keys() != files.keys():
                raise ReplayGateRefusal("replay_gate_incomplete")

        table = io.StringIO(newline="")
        writer = csv.writer(table)
        writer.writerow(COLUMNS)
        for session, dim in files:
            writer.writerow((session, dim, levels[session, dim]))
        candidate = safe_path(out / "candidate.csv")
        raw = table.getvalue().encode()
        if candidate.exists():
            if candidate.read_bytes() != raw:
                raise ReplayGateRefusal("replay_gate_candidate_mismatch")
        else:
            write_file(candidate, raw)
        receipt = compare(candidate, baseline)
        for key in ("tables", "settings_sha256"):
            if receipt["baseline"][key] != replay.manifest[key]:
                raise ReplayGateRefusal("replay_gate_baseline_changed")
        receipt["run"] = replay.manifest
        write_file(receipt_path, (json.dumps(receipt, indent=2) + "\n").encode())
        return receipt
