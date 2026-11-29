import argparse
import json
from pathlib import Path
import sys

from .errors import LabError


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m scripts.prompt_lab")
    commands = parser.add_subparsers(dest="command", required=True)
    compare = commands.add_parser("compare")
    compare.add_argument("--production", required=True)
    compare.add_argument("--proposed", required=True)
    compare.add_argument("--cases", type=Path, required=True)
    compare.add_argument("--runtime", type=Path, required=True)
    compare.add_argument("--out", type=Path, required=True)
    compare.add_argument("--repeats", type=int, default=2)
    compare.add_argument("--workers", type=int, default=8)
    compare.add_argument("--dry-run", action="store_true")
    compare.add_argument("--save-prompts", action="store_true")
    compare.add_argument("--agents", nargs="+")
    compare.add_argument("--pack")
    runtime = commands.add_parser("runtime")
    runtime.add_argument("--production", required=True)
    runtime.add_argument("--out", type=Path, required=True)
    runtime.add_argument("--tenant-policy", type=Path)
    report = commands.add_parser("report")
    report.add_argument("run", type=Path)
    judgments = commands.add_parser("judgments")
    judgments.add_argument("run", type=Path)
    judgments.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "compare":
            from .runner import compare

            agents = [agent for group in args.agents for agent in group.split(",")] if args.agents else None
            summary = compare(
                production=args.production,
                proposed=args.proposed,
                cases_path=args.cases,
                runtime_path=args.runtime,
                out=args.out,
                repeats=args.repeats,
                workers=args.workers,
                dry_run=args.dry_run,
                agents=agents,
                pack=args.pack,
                save_prompts=args.save_prompts,
            )
            print(json.dumps({"counts": summary["counts"], "guard_stops": len(summary["guard_stops"])}))
            return int(any(status != "ok" and count for status, count in summary["counts"].items()))
        if args.command == "runtime":
            from .runner import runtime_manifest

            runtime_manifest(
                args.production, args.out, json.loads(args.tenant_policy.read_text()) if args.tenant_policy else None
            )
        else:
            from .report import import_judgments, render

            if args.command == "report":
                render(args.run)
            else:
                import_judgments(args.run, args.file)
        return 0
    except LabError as error:
        print(json.dumps({"failure_code": error.code, "detail": error.detail}), file=sys.stderr)
        return 2
    except OSError, ValueError, ImportError:
        print('{"failure_code": "harness_input_or_dependency_error"}', file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
