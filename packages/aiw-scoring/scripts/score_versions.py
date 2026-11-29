"""Build "aiw-score-versions/1" import chunks, or select the sessions of the local path.

build: check a scored run against the selected label's package pins and write chunk files.
select: list the non-preview, scored sessions of an export snapshot that no chunk holds.
Both print counts, file names and sha256 values only. A refusal prints its fixed code; any
other error prints the sha256 of its type and text, never the text. Argument errors print
score_versions_arguments_invalid and exit 2, never the argument values.
"""

import argparse
import json
from pathlib import Path

from aiw_scoring.archive import SnapshotError
from aiw_scoring.hashes import digest
from aiw_scoring.saved_inputs import ReplayError
from aiw_scoring.score_versions_build import build, bundle_sessions, write_chunks, write_file
from aiw_scoring.score_versions_chunks import ORDER_RULES, ScoreVersionRefusal, canonical_json
from aiw_scoring.score_versions_pins import VERSION_LABELS, package_draft13, package_draft15
from aiw_scoring.score_versions_select import sessions_to_score

# Exceptions whose text is a fixed code by construction.
CODES = (ScoreVersionRefusal, ReplayError)


class ArgumentsInvalid(Exception):
    pass


class Parser(argparse.ArgumentParser):
    """argparse prints the offending values; this parser raises before it prints."""

    def error(self, message):
        raise ArgumentsInvalid


def run_build(args):
    chunks = build(
        args.saved,
        args.runs_root,
        order_rule=args.order_rule,
        manifest=args.manifest,
        engine_sha=args.engine_sha,
        family_ids=args.family_id,
        package=package_draft13() if args.version_label == "recovery_day_v1" else package_draft15(),
        version_label=args.version_label,
        dry_run=args.dry_run,
    )
    written = write_chunks(args.out, chunks)
    return dict(
        sessions=sum(row[1] for row in written),
        chunks=[dict(name=n, sessions=c, bytes=b, sha256=s) for n, c, b, s in written],
    )


def run_select(args):
    imported = bundle_sessions(args.imported)
    try:
        selected = sessions_to_score(args.snapshot, imported)
    except SnapshotError:
        # The snapshot error text names archive members; print the code only.
        raise ScoreVersionRefusal("score_versions_snapshot_invalid") from None
    raw = canonical_json(selected) + b"\n"
    write_file(args.out, raw)
    return dict(imported=len(set(imported)), sessions=len(selected), sha256=digest(raw))


def refusal(exc):
    if isinstance(exc, CODES):
        return dict(refusal=str(exc))
    return dict(refusal=digest(f"{type(exc).__name__}\0{exc}".encode()))


def main(argv=None):
    parser = Parser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("build")
    make.add_argument("--saved", required=True, type=Path)
    make.add_argument("--version-label", required=True, choices=tuple(VERSION_LABELS.values()))
    make.add_argument("--dry-run", action="store_true")
    make.add_argument("--runs-root", required=True, type=Path)
    make.add_argument("--order-rule", required=True, choices=ORDER_RULES)
    # The build manifest of the lab packets: cohort_rotation only.
    make.add_argument("--manifest", type=Path)
    # The engine commit that produced the levels: 7-32 lowercase hex (StepsPins.engine_sha).
    make.add_argument("--engine-sha", required=True)
    make.add_argument("--family-id", required=True, action="append")
    make.add_argument("--out", required=True, type=Path)
    pick = commands.add_parser("select")
    pick.add_argument("--snapshot", required=True, type=Path)
    # Every chunk file already built (lab and local); repeat once per file.
    pick.add_argument("--imported", required=True, action="append", type=Path)
    pick.add_argument("--out", required=True, type=Path)
    try:
        args = parser.parse_args(argv)
    except ArgumentsInvalid:
        print(json.dumps(dict(refusal="score_versions_arguments_invalid")))
        return 2
    try:
        result = run_build(args) if args.command == "build" else run_select(args)
    except Exception as exc:
        print(json.dumps(refusal(exc)))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
