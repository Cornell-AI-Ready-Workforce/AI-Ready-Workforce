"""Compare stored levels or replay the fixed sample through the lab judge.

usage: replay_gate.py compare --candidate TABLE.csv --baseline FOLDER --receipt RECEIPT.json
       replay_gate.py run --lab ROOT --baseline FOLDER (--check | --out RUN_FOLDER)

It prints "within limits" or "outside limits", the numbers and their limits. "Outside limits"
means that the levels moved; it does not mean that they got worse. The changed items hold
session ids and levels, so only the receipt lists them, and the receipt must be a new file
outside every git checkout. aiw_scoring.replay_gate describes the input files.

Reuse the output folder to resume an interrupted run.
Run exits 1 outside limits. Compare remains advisory. Both exit 2 on error.
"""

import argparse
import json
from pathlib import Path

from aiw_scoring import replay_gate_run
from aiw_scoring.engine_rerun import RerunRefusal
from aiw_scoring.replay_gate import ReplayGateRefusal, compare
from aiw_scoring.score_versions_build import write_file
from aiw_scoring.score_versions_chunks import ScoreVersionRefusal
from aiw_scoring.step_context_contract_v6 import StartRefusal

RUN_SCOPE = """Replay tests validation, repair and level calculation with unchanged requests.
It also measures drift behind the recorded lab route. Changes to the judge prompt,
rubric, facts or packet that change a request hash cause exit 2 before any model call.
The lab transport bypasses STEPS_JUDGE_ROUTE and steps_transport.py.
The baseline's replay-paths.json lists directories relative to --lab.
Use --check to verify the stored requests offline. Only --out starts a paid run."""


def summary(receipt):
    changed, largest = receipt["changed_levels"], receipt["largest_skill_shift"]
    baseline = receipt["baseline"]
    compared = [name for name in baseline["tables"] if name not in baseline["left_out"]]
    lines = [
        receipt["verdict"],
        f"Changed levels       {changed['share']:.4f}   limit {changed['limit']}"
        f"   ({changed['changed']} of {changed['compared']} comparisons)",
        f"Largest skill shift  {abs(largest['shift']):.4f}   limit {largest['limit']}"
        f"   ({largest['skill']})",
        "Shift per skill",
    ]
    for skill, row in receipt["skill_shift"].items():
        lines.append(f"  {skill:<18}{row['shift']:+.4f}   limit {row['limit']}")
    lines.append(f"Limits exceeded: {', '.join(receipt['limits_exceeded']) or 'none'}")
    lines.append(
        f"Changed items: {len(receipt['changed_items'])} of "
        f"{receipt['sessions'] * len(receipt['skill_shift'])}, from {receipt['sessions']} sessions"
    )
    lines.append(f"Compared with: {', '.join(compared)}")
    if baseline["left_out"]:
        lines.append(f"Left out, same levels as the candidate: {', '.join(baseline['left_out'])}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, epilog=RUN_SCOPE, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("compare")
    command.add_argument("--candidate", required=True, type=Path)
    command.add_argument("--baseline", required=True, type=Path)
    command.add_argument("--receipt", required=True, type=Path)
    live = commands.add_parser(
        "run", description=RUN_SCOPE, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    live.add_argument("--lab", required=True, type=Path)
    live.add_argument("--baseline", required=True, type=Path)
    mode = live.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if args.command == "run":
        return run(args)
    try:
        receipt = compare(args.candidate, args.baseline)
        write_file(args.receipt, (json.dumps(receipt, indent=2) + "\n").encode())
    except (ReplayGateRefusal, ScoreVersionRefusal) as exc:
        print(json.dumps(dict(refusal=str(exc))))
        return 2
    except OSError:
        # compare turns its own read errors into codes, so this is the receipt.
        print(json.dumps(dict(refusal="replay_gate_receipt_not_written")))
        return 2
    print(summary(receipt))
    print(f"Receipt: {args.receipt}")
    return 0


def run(args):
    try:
        replay = replay_gate_run.prepare(args.lab, args.baseline)
        print(
            f"Selected {len(replay.messages)} requests for "
            f"{len({s for s, _ in replay.messages})} sessions.",
            flush=True,
        )
        if args.check:
            return 0
        receipt = replay_gate_run.execute(replay, args.baseline, args.out)
    except (ReplayGateRefusal, ScoreVersionRefusal, StartRefusal, RerunRefusal) as exc:
        print(json.dumps(dict(refusal=str(exc))))
        return 2
    except Exception as exc:
        # File, packet and provider exceptions can include private inputs.
        print(json.dumps(dict(refusal="replay_gate_run_failed", error=type(exc).__name__)))
        return 2
    print(summary(receipt))
    print(f"Receipt: {args.out / 'receipt.json'}")
    return int(receipt["verdict"] == "outside limits")


if __name__ == "__main__":
    raise SystemExit(main())
