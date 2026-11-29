from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import multiprocessing
import sys
from pathlib import Path
from types import SimpleNamespace
import yaml

from .cases import content_hash, load_cases
from .errors import LabError, safe_error_code
from .guard import RateLimitGuard
from .runtime import AGENTS, SERVICE_BY_AGENT, production_environment, route_for
from .packets import pack_path
from .storage import private_dir, write_json, write_text
from .trees import check_environment, git, prepare_tree, resolve_ref
from .worker import worker_main

HARNESS_TREE = Path(__file__).resolve().parents[4]


class Worker:
    def __init__(self, mp, tree, guard, scratch=None, *, environment, semaphore=None):
        self.scratch = scratch
        self.connection, child = mp.Pipe()
        self.process = mp.Process(target=worker_main, args=(child, str(tree), guard, environment, scratch, semaphore))
        self.process.start()
        child.close()
        try:
            self.receive()
        except BaseException:
            self.close()
            raise

    def send(self, **command):
        self.connection.send(command)

    def receive(self):
        try:
            message = self.connection.recv()
        except EOFError:
            raise LabError("arm_worker_exited") from None
        if message["status"] not in {"ready", "ok"}:
            raise LabError(message["failure_code"], status=message["status"], detail=message.get("detail"))
        return message.get("value")

    def close(self):
        try:
            if self.process.is_alive():
                try:
                    self.send(action="stop")
                except BrokenPipeError, OSError:
                    pass
            self.process.join(timeout=5)
            if self.process.is_alive():
                self.process.terminate()
                self.process.join(timeout=5)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(timeout=5)
        finally:
            self.connection.close()
            if self.scratch is not None:
                self.scratch.drop()


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def runtime_manifest(production, out, tenant_policy=None):
    sha = resolve_ref(HARNESS_TREE, production, production=True)
    tree = prepare_tree(HARNESS_TREE, sha)
    check_environment(HARNESS_TREE, tree)
    environment = production_environment(tree, sha)
    mp = multiprocessing.get_context("spawn")
    worker = Worker(mp, tree, RateLimitGuard(mp), environment=environment["worker"])
    try:
        worker.send(action="runtime", sha=sha, policy=tenant_policy, environment=environment)
        value = worker.receive()
        write_json(out, value)
        return value
    finally:
        worker.close()


def compare(
    *,
    production,
    proposed,
    cases_path,
    runtime_path,
    out,
    repeats=2,
    workers=8,
    dry_run=False,
    agents=None,
    pack=None,
    save_prompts=False,
):
    if repeats < 1 or workers < 1:
        raise LabError("positive_repeats_and_workers_required")
    out = out.expanduser().resolve()
    common = Path(git(HARNESS_TREE, "rev-parse", "--path-format=absolute", "--git-common-dir")).parent
    if out.is_relative_to(common) or out.is_relative_to(HARNESS_TREE):
        raise LabError("output_inside_checkout")
    cases = load_cases(cases_path)
    if agents:
        if set(agents) - set(AGENTS):
            raise LabError("unknown_agent_filter")
        cases = [case for case in cases if case.agent in agents]
    if not cases:
        raise LabError("empty_case_set")
    runtime = json.loads(runtime_path.read_text())
    runtime.pop("lab", None)
    if pack is not None:
        runtime["pack"] = pack
    for case in cases:
        route_for(runtime, case.agent)
    shas = dict(
        production=resolve_ref(HARNESS_TREE, production, production=True), proposed=resolve_ref(HARNESS_TREE, proposed)
    )
    if runtime.get("production_sha") != shas["production"]:
        raise LabError("runtime_production_sha_mismatch")
    trees = {arm: prepare_tree(HARNESS_TREE, sha) for arm, sha in shas.items()}
    if runtime.get("environment") != production_environment(trees["production"], shas["production"]):
        raise LabError("runtime_environment_mismatch")
    for tree in trees.values():
        check_environment(HARNESS_TREE, tree)
    snapshots = {}
    for case in cases:
        path = pack_path(case, SimpleNamespace(arm="proposed", tree=trees["proposed"], runtime=runtime))
        if path:
            snapshots[case.id] = dict(path=str(path), sha256=content_hash(path))
    if snapshots:
        runtime["pack_snapshots"] = snapshots
    case_bytes = cases_path.read_bytes()
    identity = dict(
        run_id=out.name,
        harness_sha=git(HARNESS_TREE, "rev-parse", "HEAD"),
        harness_dirty=bool(git(HARNESS_TREE, "status", "--porcelain", "--untracked-files=all")),
        arms={arm: dict(ref=ref, sha=shas[arm]) for arm, ref in (("production", production), ("proposed", proposed))},
        runtime=runtime,
        case_set_sha256=hashlib.sha256(case_bytes).hexdigest(),
        repeats=repeats,
    )
    manifest_path = out / "manifest.json"
    if manifest_path.exists():
        previous = json.loads(manifest_path.read_text())
        previous.get("runtime", {}).pop("lab", None)
        if any(previous.get(key) != value for key, value in identity.items()):
            raise LabError("run_manifest_mismatch")
    private_dir(out)
    private_dir(out / "frozen")
    serialized = [case.model_dump(mode="json") for case in cases]
    write_text(out / "cases.yaml", yaml.safe_dump(serialized, sort_keys=False))
    manifest = {
        **identity,
        "runtime": {**runtime, "lab": dict(workers=workers, dry_run=dry_run, agents=agents)},
        "started_at": timestamp(),
        "finished_at": None,
        "pack_sha256": {},
        "calls": [],
        "freeze_calls": {},
    }
    write_json(manifest_path, manifest)
    mp = multiprocessing.get_context("spawn")
    guard = RateLimitGuard(mp)
    processes = {}
    capacities = {arm: mp.BoundedSemaphore(workers) for arm in shas}
    service_cases = {
        service: [row for row in serialized if SERVICE_BY_AGENT[row["agent"]] == service]
        for service in set(SERVICE_BY_AGENT[case.agent] for case in cases)
    }
    configs = {
        arm: dict(
            arm=arm,
            arm_sha=sha,
            tree=str(trees[arm]),
            harness_sha=identity["harness_sha"],
            runtime=runtime,
            out=str(out),
            repeats=repeats,
            workers=workers,
            dry_run=dry_run,
            save_prompts=save_prompts,
        )
        for arm, sha in shas.items()
    }
    try:
        for arm, tree in trees.items():
            for service in service_cases:
                scratch = None
                if service == "api":
                    from .adapters.assistant_state import ScratchDatabase

                    scratch = ScratchDatabase(out, arm)
                processes[arm, service] = Worker(
                    mp, tree, guard, scratch, environment=runtime["environment"][service], semaphore=capacities[arm]
                )
        freezes = {}
        for service, selected in service_cases.items():
            process = processes["production", service]
            process.send(action="freeze", config=configs["production"], cases=selected)
            freezes.update(process.receive())
        for (arm, service), process in processes.items():
            process.send(action="run", config=configs[arm], cases=service_cases[service], freezes=freezes)
        rows = [row for process in processes.values() for row in process.receive()]
        stopped = [
            dict(case_id=case_id, arm="production", stage="freeze", reason=value["guard_reason"])
            for case_id, value in freezes.items()
            if value.get("failure_code") == "guard_stopped"
        ]
        stopped.extend(
            dict(
                case_id=row["case_id"],
                arm=row["arm"],
                repeat=row["repeat"],
                stage="run",
                reason=row["output"]["guard_reason"],
            )
            for row in rows
            if row["failure_code"] == "guard_stopped"
        )
        summary = dict(
            counts=dict(Counter(row["status"] for row in rows)),
            guard_stops=stopped,
            rate_limit_guard_stopped=guard.stopped.is_set(),
            served_model_mismatch=guard.model_mismatch.is_set(),
            frozen_calls={key: value.get("calls", []) for key, value in freezes.items()},
        )
        manifest["pack_sha256"] = {
            arm: {row["case_id"]: row["pack_sha256"] for row in rows if row["arm"] == arm} for arm in shas
        }
        manifest["calls"] = [
            dict(case_id=row["case_id"], arm=row["arm"], repeat=row["repeat"], **call)
            for row in rows
            for call in row["calls"]
        ]
        manifest["freeze_calls"] = summary["frozen_calls"]
        write_json(out / "summary.json", summary)
        manifest["finished_at"] = timestamp()
        return summary
    finally:
        cleanup_errors = []
        for (arm, service), process in processes.items():
            try:
                process.close()
            except Exception as error:
                cleanup_errors.append(dict(arm=arm, service=service, failure_code=safe_error_code(error)))
        if cleanup_errors:
            manifest["cleanup_errors"] = cleanup_errors
        write_json(manifest_path, manifest)
        if cleanup_errors and sys.exception() is None:
            raise LabError("scratch_cleanup_failed")
