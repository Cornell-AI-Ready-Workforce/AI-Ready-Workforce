"""Own the disposable, resource-limited pre-batch stack and its cleanup (#406)."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
import secrets
import signal
import socket
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/api"))
from scripts.scale_replay_inputs import add_delay_options, delay_distributions, prepare_arrivals, workload_contract
from scripts.scale_local import check_project, local_stack, remove_driver, remove_project_images
from scripts.scale_latency import add_capacity_report, apply_server_latencies, latency_summary


def service_origins(rows, service, port, count):
    origins = [f"http://127.0.0.1:{p['PublishedPort']}" for c in rows if c["Service"] == service
               for p in c["Publishers"] if p["TargetPort"] == port and p["PublishedPort"]]
    if len(set(origins)) != count:
        raise RuntimeError(f"Every {service} replica needs a loopback port")
    return sorted(origins)


def add_worker_report(report_path, log_path, assumptions, *, total_slots):
    from scripts.scale_replay_report import markdown_report, replay_report
    report = json.loads(report_path.read_text())
    events = []
    score_jobs = set()
    with log_path.open() as lines:
        for line in lines:
            start = line.find('{"event": "job_')
            if start >= 0 and line.startswith(('{"event": "job_submitted"', '{"event": "job_claimed"'), start):
                job = json.loads(line[start:])
                if job["job_type"] == "score":
                    score_jobs.add(job["job_id"])
            start = line.find('{"event": "scale_')
            if start >= 0 and not line.startswith('{"event": "scale_pool_acquire"', start):
                events.append(json.loads(line[start:]))
    waits = [row["queue_wait_ms"] for row in events
             if row["event"] == "scale_queue_wait" and row["job_type"] == "score"]
    active, samples = {}, []
    for row in sorted((row for row in events if row["event"] == "scale_worker_slots"), key=lambda row: row["timestamp"]):
        active[row["worker"]] = row["slots_in_use"]
        samples.append({"timestamp": row["timestamp"], "in_use": sum(active.values())})
    report["worker_model_assumptions"] = assumptions
    report["score_job_queue_wait_ms"] = latency_summary(waits) if waits else None
    report["worker_slots"] = {"configured": total_slots, "peak_in_use": max((s["in_use"] for s in samples), default=0),
                              "samples": samples}
    replay = replay_report(events, seed=assumptions.get("seed"), workload=assumptions.get("workload", {}),
                           distributions=assumptions.get("distributions", {}))
    expected = Counter(set(assumptions.get("replay_targets", [])))
    observed = Counter(job["replay_target"] for job in replay["jobs"])
    replay["unexpected_score_jobs"] = (observed - expected).total()
    replay["submissions_without_replay"] = len(score_jobs.difference(job["job_id"] for job in replay["jobs"]))
    report["score_replay"] = replay
    failures = list(replay["incomplete_codes"])
    if replay["unexpected_score_jobs"]:
        failures.append("unexpected_score_jobs")
    if not waits or not samples or expected - observed or not replay["jobs"] or replay["submissions_without_replay"]:
        failures.append("missing_worker_measurements")
    for failure in dict.fromkeys(failures):
        report["failures"].append(failure)
    if failures:
        replay["complete"] = False
        report["passed"] = False
    report_path.write_text(json.dumps(report, indent=2) + "\n")
    markdown = report_path.with_suffix(".md")
    markdown.write_text((markdown.read_text() if markdown.exists() else "") + markdown_report(replay))


# A signal during Popen is held until `process` is set inside the try, so the except can kill its group.
_signals = {"spawning": False, "pending": 0}


def git_revision():
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()


def load_identity():
    revision = git_revision()
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True)
    return {"revision": revision, "dirty": bool(status.strip())}


def run(args: list[str], **kwargs):
    display_args = ["<manifest>" if index and args[index - 1] == "--family-manifest" else value
                    for index, value in enumerate(args)]
    print("+ " + " ".join(display_args), flush=True)
    if kwargs.pop("capture_output", False):
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    process = None
    _signals["spawning"] = True
    try:
        process = subprocess.Popen(args, cwd=ROOT, start_new_session=True, **kwargs)
        _signals["spawning"] = False
        pending, _signals["pending"] = _signals["pending"], 0
        if pending:
            raise SystemExit(128 + pending)
        stdout, stderr = process.communicate()
    except BaseException:
        _signals["spawning"], _signals["pending"] = False, 0
        if process is not None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        raise
    if process.returncode:
        raise subprocess.CalledProcessError(process.returncode, display_args)
    return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


def check_host_network(compose, port):
    image = run([*compose, "config", "--images", "postgres"], capture_output=True, text=True).stdout.strip()
    try:
        run(["docker", "run", "--rm", "--network", "host", image, "pg_isready",
             "-h", "127.0.0.1", "-p", str(port), "-t", "3", "-U", "aiw", "-d", "aiw_scale_gate"])
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            f"The load driver cannot reach PostgreSQL on 127.0.0.1:{port} through Docker host networking. "
            "Colima works. Docker Desktop for Mac requires its host networking setting to be enabled."
        ) from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plans", "load"))
    parser.add_argument("--sessions", type=int, default=20_000)
    parser.add_argument("--tenants", type=int, default=2)
    parser.add_argument("--random-seed", type=int, default=406)
    parser.add_argument("--seed", type=int, default=406)
    add_delay_options(parser)
    parser.add_argument("--participants", type=int, default=200)
    parser.add_argument("--api-containers", type=int, default=3)
    parser.add_argument("--app-containers", type=int, default=1)
    parser.add_argument("--worker-containers", type=int, default=3)
    parser.add_argument("--family-manifest", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--active-seconds", type=float, default=300)
    parser.add_argument("--output", type=Path, default=ROOT / "output/db-scale")
    args = parser.parse_args()
    args.output = args.output.resolve()
    if min(args.sessions, args.tenants, args.participants, args.api_containers,
           args.app_containers, args.worker_containers) < 1 or args.active_seconds <= 0:
        parser.error("Counts and duration must be positive")
    if args.mode == "load" and args.participants >= 200 and args.worker_containers < 3:
        parser.error("For 200 or more participants, set --worker-containers to at least 3")
    try:
        distributions = delay_distributions(args)
    except ValueError as exc:
        parser.error(str(exc))
    with local_stack(args.output, parser) as project, TemporaryDirectory(dir=args.output.parent) as private:
        run_stack(args, parser, project, distributions, private)


def run_stack(args, parser, project, distributions, private):
    assumptions = {"seed": args.seed, "distributions": distributions,
                   "workload": workload_contract(args) if args.mode == "load" else {},
                   "delay_assumption": "Capped lognormal; defaults: median 26 s, p95 109 s, cap 175 s.",
                   "score_schedule": "actual steps judge and card sends, every stage",
                   "feedback_calls": "one delay per actual feedback provider call",
                   "replay_targets": []}
    compose_env = {**os.environ, "AIW_SCALE_SEED": str(args.seed)}
    if args.mode == "load":
        assumptions.update(load_identity())
        assumptions["workload"]["app_containers"] = args.app_containers
        compose_env["AIW_GIT_SHA"] = assumptions["revision"]
        compose_env["AIW_SCALE_BINDING_SECRET"] = secrets.token_hex(32)
    for kind, distribution in distributions.items():
        compose_env.update({f"AIW_SCALE_{kind.upper()}_DELAY_{name.upper()}": str(value)
                            for name, value in distribution.items()})
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", int(os.environ.get("AIW_SCALE_DB_PORT", "0"))))
        port = listener.getsockname()[1]
    os.environ["AIW_SCALE_DB_PORT"] = str(port)
    if port in {5432, 5433, 55433}:
        parser.error("Scale stack may not use an existing shared database port")
    compose = ["docker", "compose", "-p", project, "-f", "deploy/scale/compose.yml"]
    owner = f"postgresql+psycopg://aiw:aiw@127.0.0.1:{port}/aiw_scale_gate"
    stop, stats, stats_errors = threading.Event(), [], []
    sampler = None
    cidfile = None
    building = False
    report_path = None
    services = {}
    def interrupted(signum, _frame):
        if _signals["spawning"]:
            _signals["pending"] = signum
            return
        raise SystemExit(128 + signum)
    previous_handlers = {sig: signal.signal(sig, interrupted) for sig in (signal.SIGINT, signal.SIGTERM)}

    def sample(containers):
        while not stop.is_set():
            try:
                result = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{json .}}", *containers],
                                        check=True, capture_output=True, text=True, timeout=15)
                stats.extend({"elapsed_seconds": time.monotonic() - stats_started, **json.loads(line)}
                             for line in result.stdout.splitlines())
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                stats_errors.append(type(exc).__name__)
            stop.wait(5)

    try:
        run([*compose, "up", "-d", "--wait", "postgres"])
        if args.mode == "load":
            check_host_network(compose, port)
            report_path = args.output / "load.json"
        # The seeder runs an in-process steps score in both modes, which requires the engine revision.
        revision = assumptions["revision"] if args.mode == "load" else git_revision()
        seed_env = {**os.environ, "AIW_SCALE_OWNER_URL": owner, "AIW_GIT_SHA": revision}
        run([sys.executable, "apps/api/scripts/seed_scale.py", "--family-manifest", str(args.family_manifest),
             "--mode", args.mode, "--sessions", str(args.sessions), "--tenants", str(args.tenants), "--random-seed", str(args.random_seed),
             "--participants", str(args.participants), "--output", str(args.output)],
            env=seed_env)
        password = (args.output / "runtime-password").read_text()
        os.environ["AIW_SCALE_RUNTIME_PASSWORD"] = password
        runtime = f"postgresql+psycopg://aiw_scale_runtime:{password}@127.0.0.1:{port}/aiw_scale_gate"
        if args.mode == "plans":
            plan_report = args.output / "plans.json"
            run([sys.executable, "-m", "pytest", "apps/api/tests/test_db_scale_gate.py",
                 "apps/api/tests/test_scale_read_capture.py", "-q"], env={
                **os.environ, "AIW_SCALE_DB_URL": runtime,
                "AIW_GIT_SHA": revision,
                "AIW_SCALE_MANIFEST": str(args.output / "participants.json"), "AIW_SCALE_OUTPUT": str(args.output),
                "AIW_TEST_ADMIN_URL": owner, "AIW_TEST_REQUIRE_DB": "1",
                **({"AIW_SCALE_BASELINE": str(args.baseline.resolve())} if args.baseline else {}),
            })
            if not plan_report.is_file() or json.loads(plan_report.read_text()).get("passed") is not True:
                raise RuntimeError("Plan gate requires a fresh passing plans.json from this run")
        else:
            assumptions["replay_targets"] = prepare_arrivals(args.output / "participants.json", seed=args.seed)
            building = True
            run([*compose, "up", "-d", "--build", "--wait", "--scale", f"api={args.api_containers}",
                 "--scale", f"worker={args.worker_containers}", "--scale", f"app={args.app_containers}",
                 "api", "worker", "app"],
                env={**compose_env, "AIW_SCALE_RUNTIME_PASSWORD": password, "AIW_SCALE_DB_PORT": str(port)})
            inventory = run([*compose, "ps", "--format", "json"], capture_output=True, text=True).stdout
            all_rows = json.loads(inventory) if inventory.lstrip().startswith("[") else [json.loads(line) for line in inventory.splitlines()]
            all_rows = [row for row in all_rows if row["State"] == "running"]
            expected = {"postgres": 1, "worker": args.worker_containers,
                        "api": args.api_containers, "app": args.app_containers}
            for service, count in expected.items():
                running = {row["ID"] for row in all_rows if row["Service"] == service}
                if len(running) != count:
                    raise RuntimeError(f"Expected {count} running {service} containers, found {len(running)}")
            origins = service_origins(all_rows, "api", 8000, args.api_containers)
            apps = service_origins(all_rows, "app", 3000, args.app_containers)
            services = {row["Name"]: row["Service"] for row in all_rows}
            # Profile in the same one-CPU API image before mixed traffic starts.
            # Pin one replica: exec and cp otherwise pick different API containers.
            with (args.output / "participants.json").open("rb") as manifest:
                run([*compose, "exec", "-T", "--index", "1", "api", "python", "apps/api/scripts/profile_scale_launch.py",
                     "--manifest", "/dev/stdin", "--output", "/tmp/launch.json", "--no-profile"], stdin=manifest)
            run([*compose, "cp", "--index", "1", "api:/tmp/launch.json", str(args.output / "launch.json")])
            stats_started = time.monotonic()
            sampler = threading.Thread(target=sample, args=([row["ID"] for row in all_rows],), daemon=True)
            sampler.start()
            driver = f"{project}-driver"
            cidfile = Path(private) / "driver.cid"
            # Use the VM's loopback to avoid Colima's SSH port forward.
            # The host UID and GID let the driver read the private manifest and share reports.
            command = [
                "docker", "run", "--rm", "--init", "--name", driver, "--cidfile", str(cidfile), "--network", "host",
                "--label", f"aiw.scale.owner={os.environ['AIW_SCALE_OWNER']}",
                "--env", "AIW_SESSION_BINDING_SECRET",
                "--ulimit", "nofile=65536:65536", "--user", f"{os.getuid()}:{os.getgid()}",
                "-v", f"{args.output}:{args.output}", f"{project}-api",
                "python", "apps/api/scripts/workspace_load.py", "--mode", "batch",
                "--base-url", origins[0], "--manifest", str(args.output / "participants.json"),
                "--participants", str(args.participants), "--seed", str(args.seed), "--allow-pending",
                "--active-seconds", str(args.active_seconds), "--output", str(args.output / "load.json"),
            ]
            for origin in origins[1:]:
                command += ["--api-base-url", origin]
            for origin in apps:
                command += ["--app-base-url", origin]
            run(command, env={**os.environ, "AIW_SESSION_BINDING_SECRET": compose_env["AIW_SCALE_BINDING_SECRET"]})
    finally:
        for sig in previous_handlers:
            signal.signal(sig, signal.SIG_IGN)
        stop.set()
        try:
            if cidfile is not None and cidfile.is_file():
                remove_driver(cidfile, driver)
            if sampler:
                sampler.join(timeout=20)
                if sampler.is_alive():
                    stats_errors.append("sampler_timeout")
                (args.output / "container-stats.json").write_text(json.dumps({
                    "samples": stats, "errors": stats_errors, "services": services,
                }, indent=2) + "\n")
                for service in ("postgres", "api", "worker", "app"):
                    (args.output / f"{service}-stats.json").write_text(json.dumps({
                        "samples": [sample for sample in stats if services.get(sample["Name"]) == service],
                        "errors": stats_errors,
                    }, indent=2) + "\n")
            with (args.output / "containers.log").open("w") as log:
                logs = subprocess.run([*compose, "logs", "--no-color"], cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
            if report_path is not None and report_path.is_file():
                report = json.loads(report_path.read_text())
                if logs.returncode:
                    report["failures"].append("incomplete_container_logs")
                if stats_errors:
                    report["failures"].append("resource_sampling_failed")
                if set(services) - {sample["Name"] for sample in stats}:
                    report["failures"].append("missing_container_samples")
                with (args.output / "containers.log").open() as lines:
                    apply_server_latencies(report, lines)
                    lines.seek(0)
                    add_capacity_report(report, stats, services, lines)
                report_path.write_text(json.dumps(report, indent=2) + "\n")
                add_worker_report(args.output / "load.json", args.output / "containers.log", assumptions,
                                  # Eight slots from the concurrency, and one for jobs that call no model.
                                  total_slots=args.worker_containers * 9)
        finally:
            try:
                check_project(project, starting=False)
                run([*compose, "down", "--volumes", "--remove-orphans"])
            finally:
                try:
                    if building:
                        remove_project_images(project, run)
                finally:
                    (args.output / "runtime-password").unlink(missing_ok=True)
                    os.environ.pop("AIW_SCALE_RUNTIME_PASSWORD", None)
                    for sig, handler in previous_handlers.items():
                        signal.signal(sig, handler)
    if logs.returncode:
        raise RuntimeError("Incomplete container logs")
    if args.mode == "load" and not json.loads((args.output / "load.json").read_text())["passed"]:
        raise RuntimeError("Load gate failed; inspect load.json")


if __name__ == "__main__":
    main()
