"""Say whether a table of levels moved more than repeat noise. Advisory: it gates nothing.

usage: replay_gate.py compare --candidate TABLE.csv --baseline FOLDER --receipt RECEIPT.json

It prints "within limits" or "outside limits", the numbers and their limits. "Outside limits"
means that the levels moved; it does not mean that they got worse. The changed items hold
session ids and levels, so only the receipt lists them, and the receipt must be a new file
outside every git checkout. aiw_scoring.replay_gate describes the input files.

Exit 0 for both verdicts, 2 when the input or the receipt path is refused.
"""

import argparse
import json
from pathlib import Path

from aiw_scoring.replay_gate import ReplayGateRefusal, compare
from aiw_scoring.score_versions_build import write_file
from aiw_scoring.score_versions_chunks import ScoreVersionRefusal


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
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("compare")
    command.add_argument("--candidate", required=True, type=Path)
    command.add_argument("--baseline", required=True, type=Path)
    command.add_argument("--receipt", required=True, type=Path)
    args = parser.parse_args(argv)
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


if __name__ == "__main__":
    raise SystemExit(main())
