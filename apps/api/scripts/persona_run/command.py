"""Run from the checkout with uv run python apps/api/scripts/persona_run/command.py BUNDLE --dry-run."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID
from zipfile import ZipFile

import httpx

SCRIPT_ROOT = Path(__file__).resolve().parents[1]
for root in (SCRIPT_ROOT.parent, SCRIPT_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from aiw_ops_lib.scenario_bundles import digest, read_folder
from scripts.persona_run import report
from scripts.persona_run.driver import ActionError, Driver
from scripts.persona_run.player import AuthorFileError, Player, Task, tasks


def export_rows(archive: bytes, run_id: str, kind: str, name: str) -> list[dict]:
    with ZipFile(io.BytesIO(archive)) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
        if manifest["run_id"] != run_id or manifest["export_kind"] != kind:
            raise ValueError("wrong_export")
        path = f"records/{name}.jsonl"
        body = bundle.read(path)
        if hashlib.sha256(body).hexdigest() != manifest["files"][path]["sha256"]:
            raise ValueError("export_checksum")
        return [json.loads(line) for line in body.splitlines()]


def scores(derived: bytes, raw: bytes, run_id: str, session_ids: list[str], units: list[Task]) -> list[dict]:
    served = [row for row in export_rows(derived, run_id, "derived", "scores") if row["served"]]
    calls = export_rows(raw, run_id, "raw", "llm_calls")
    if sorted(row["session_id"] for row in served) != sorted(session_ids):
        raise ValueError("served_sessions_mismatch")
    results = []
    for sid, task in zip(session_ids, units, strict=True):
        score = next(row for row in served if row["session_id"] == sid)
        record = score["session_record"]
        if (score["scoring_protocol"] != "steps_v1" or not task.pins.items() <= record["pins"].items()
                or set(record["dimensions"]) != set(task.dimensions.values())):
            raise ValueError("unit_mismatch")
        judged = {key: record["dimensions"][dim]["item_statuses"][key] for key, dim in task.dimensions.items()}
        local = [call for call in calls if call["session_id"] == sid]
        prices = [call["cost_usd"] for call in local]
        total = sum(Decimal(value) for value in prices) if prices and None not in prices else None
        results.append({
            "judged": judged, "judge_route": record["pins"]["model_route"],
            "model_ids": sorted({call["model_id_served"] for call in local}),
            "cost_usd": str(total) if total is not None else None,
            "levels": {key: cell["level"] for key, cell in record["dimensions"].items()},
        })
    return results


def local_origin(base_url: str) -> str:
    parsed = urlsplit(base_url)
    if (parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
            or parsed.username is not None or parsed.query or parsed.fragment or parsed.path not in {"", "/"}):
        raise ValueError("loopback_http_required")
    _ = parsed.port
    return base_url.rstrip("/")


def run(args, units, plan, fingerprint, sessions):
    from scripts.generation_tooling import add_connection_arguments, client_from_args
    from scripts.research_export_client import download_research_export
    from scripts.seed_qa_session import load_local_runtime_env, seed_qa_session

    failures = []
    step = "author_files"
    driver = None
    persona = None
    try:
        player = Player.load(args.model, fingerprint, units, args.bundle)
        step = "local_stack"
        load_local_runtime_env()
        parser = argparse.ArgumentParser()
        add_connection_arguments(parser)
        seed_args = parser.parse_args([])
        base_url = seed_args.base_url = local_origin(args.base_url)
        seed_args.manifest = args.bundle / "manifest.yaml"
        seed_args.state = "fresh"
        seed_args.app_base_url = base_url
        seed_args.feedback_condition = "ai_feedback_chat"
        staff = client_from_args(seed_args)
        with httpx.Client(base_url=base_url, trust_env=False, timeout=httpx.Timeout(30, read=900)) as client:
            for persona in plan:
                step = "seed"
                driver = None
                if digest(read_folder(args.bundle)) != fingerprint:
                    raise ActionError("bundle_changed")
                seed = seed_qa_session(seed_args, progress=lambda message: None)
                driver = Driver(client)
                played = driver.session(seed, player, persona, units)
                run_id = str(UUID(seed["run_id"]))
                url = f"{base_url}/v1/assessment-runs/{run_id}/research-export"
                driver.step = "derived_export"
                derived = download_research_export(url, kind="derived", headers=staff.headers)
                driver.step = "raw_export"
                raw = download_research_export(url, kind="raw", headers=staff.headers)
                driver.step = "judge_results"
                results = scores(derived.content, raw.content, run_id, [row["session_id"] for row in played], units)
                completed = []
                for task, row, score in zip(units, played, results, strict=True):
                    driver.task = task.number
                    matched = report.match(persona, task.number, set(task.planned(persona)),
                                           row.pop("observed"), score.pop("judged"))
                    completed.append({**matched, **row, **score, "player_model": player.model})
                # A second task depends on the first. Restart only the unfinished person.
                sessions.extend(completed)
        # The last person has no subsequent seed check.
        step = "bundle_check"
        driver = None
        if digest(read_folder(args.bundle)) != fingerprint:
            raise ActionError("bundle_changed")
    except (Exception, KeyboardInterrupt) as exc:
        # Exceptions from the API, model and validators can contain credentials or authored content.
        failure = {"step": driver.step if driver else step, "error": type(exc).__name__}
        if isinstance(exc, (ActionError, AuthorFileError)):
            failure["error"] = str(exc)
        if persona:
            failure.update(asdict(persona))
        if driver:
            failure["task"] = driver.task
        if isinstance(exc, httpx.HTTPStatusError):
            failure["http_status"] = exc.response.status_code
        failures.append(failure)
    return report.receipt(fingerprint, sessions, failures)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--base-url")
    parser.add_argument("--model")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--single", action="store_true")
    mode.add_argument("--fleet", action="store_true")
    mode.add_argument("--two-more", action="store_true")
    args = parser.parse_args(argv)
    args.bundle = args.bundle.resolve()
    if not args.dry_run and not ((args.single or args.fleet or args.two_more) and args.model and args.base_url):
        parser.error("live runs require --single, --fleet or --two-more, plus --model and --base-url")
    try:
        if args.base_url:
            local_origin(args.base_url)
        bundle = read_folder(args.bundle)
        fingerprint = digest(bundle)
        units = tasks(bundle["scoring"])
    except Exception as exc:
        parser.error(f"Check the local origin and scoring bundle ({type(exc).__name__})")
    plan = report.PLAN[:1] if args.single else report.PLAN
    if args.two_more:
        plan = report.FOLLOW_UP
    numbers = [task.number for task in units]
    if args.dry_run:
        print(json.dumps({
            "bundle_digest": fingerprint, "tasks": numbers,
            "item_count": len(units[0].tiers), "sessions_per_task": [
                {**asdict(persona), "planned_items": list(units[0].planned(persona))} for persona in plan
            ],
            "output": str(args.bundle.parent / (report.SINGLE if args.single else report.RESULT)),
        }, indent=2))
        return 0
    try:
        sessions, plan = report.resume(args.bundle, fingerprint, numbers, args.model, plan)
    except (OSError, KeyError, TypeError, ValueError):
        parser.error("Check the saved run, model and task plan. --two-more requires a matching fleet finding.")
    result = run(args, units, plan, fingerprint, sessions)
    report.write(args.bundle, result, single=args.single, follow_up=args.two_more)
    print(json.dumps({key: result[key] for key in ("status", "no_chance", "findings")}))
    return int(result["status"] == "failed")


if __name__ == "__main__":
    raise SystemExit(main())
