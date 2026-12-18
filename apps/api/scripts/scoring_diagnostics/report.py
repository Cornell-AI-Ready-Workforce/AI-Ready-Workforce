"""Summarize every diagnostic attempt and replay levels through a named reference revision."""

import argparse
import json
import subprocess
from pathlib import Path

from aiw_scoring.engine_api import compile_unit

from scripts.scoring_diagnostics.decisions import compare_decisions, replay_decision
from scripts.scoring_diagnostics.observation import digest


def summarize(path, *, rubric, reference_derive):
    rows = [json.loads(line) for line in Path(path).read_text().splitlines()]
    decisions = [row for row in rows if row["event"] == "decision"]
    replays = []
    for row in decisions:
        decision = row["decision"]
        inputs = decision["calculation"]
        current = replay_decision(decision, rubric=rubric)
        prior = reference_derive(rubric, inputs["items"], inputs["floor"], inputs["faults"], inputs["leak"],
                                 dimension=decision["dimension"], tiers=inputs["tiers"])
        replays.append(dict(dimension=decision["dimension"], current_matches=current["matches"],
                            reference_matches=prior == current["calculated"], calculated=current["calculated"]))
    comparisons = []
    for dimension in sorted({row["decision"]["dimension"] for row in decisions}):
        selected = [row["decision"] for row in decisions if row["decision"]["dimension"] == dimension]
        for index, value in enumerate(selected[1:], start=2):
            comparisons.append(dict(dimension=dimension, first=1, other=index,
                                    differences=compare_decisions(selected[0], value)))
    repeats = [row for row in rows if row["event"] == "repeat_end"]
    starts = [row for row in rows if row["event"] == "repeat_start"]
    jobs = [row for row in rows if row["event"] == "full_job_end"]
    calls = [row for row in rows if row["event"] == "call"]
    verdicts = {row["nonce"]: row for row in rows if row["event"] == "engine_verdict"}
    failures = [row for row in calls if row["transport_error"] is not None or row["status"] != 200
                or verdicts.get(row["nonce"], {}).get("failed") is True]
    unknown = [row["nonce"] for row in calls if row["nonce"] not in verdicts and row not in failures]
    return dict(path=str(path), setup=next(row for row in rows if row["event"] == "setup"),
                repeats=repeats, repeat_attempts=len(starts),
                repeat_completed=sum(row["accepted"] for row in repeats),
                repeat_failed_or_unfinished=len(starts) - sum(row["accepted"] for row in repeats),
                jobs=jobs, unfinished_jobs=sum(row["event"] == "submit_start" for row in rows) - len(jobs),
                call_count=len(calls), known_call_failures=failures, unclassified_call_nonces=unknown,
                engine_verdicts=list(verdicts.values()), calls=calls,
                stream_observations=[row for row in rows if row["event"] == "stream"],
                cache_observations=[row for row in rows if row["event"] == "reply"],
                replays=replays, comparisons=comparisons)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("journals", type=Path, nargs="+")
    args = parser.parse_args()
    fixture = json.loads(args.fixture.read_bytes())
    session = next(row for row in fixture["tables"]["sessions"] if row["id"] == fixture["target_session_id"])
    unit = session["instrument_snapshot"]["scoring_unit"]
    files = {name: text for name, text in unit["files"].items() if name != unit.get("wording")}
    resolved = compile_unit(files, unit["rubric"], unit["binding"], unit.get("dimensions"))
    source = subprocess.check_output(["git", "show", f"{args.reference}:packages/aiw-scoring/src/aiw_scoring/levels.py"])
    namespace = {"__name__": "reference_levels"}
    exec(compile(source, "reference_levels.py", "exec"), namespace)
    summaries = [summarize(path, rubric=resolved.rubric, reference_derive=namespace["derive_level"])
                 for path in args.journals]
    if any(row["setup"]["fixture_sha256"] != digest(args.fixture.read_bytes()) for row in summaries):
        raise ValueError("diagnostic_fixture_mismatch")
    result = dict(reference=args.reference, reference_levels_sha256=digest(source), experiments=summaries)
    with args.output.open("x") as stream:
        json.dump(result, stream, indent=2)
    args.output.chmod(0o600)


if __name__ == "__main__":
    main()
