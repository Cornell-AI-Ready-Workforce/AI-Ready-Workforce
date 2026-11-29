"""Score the sessions a score_versions select list names on all 4 dimensions (draft 13).

Reads the select list (a JSON list of session ids) and the research export snapshot,
builds every packet and context first, then writes <runs-root>/<run-name> and the runs
root index.csv and facts/ (engine_local_run). The judge is the lab LiteLLM route: it reads
AIW_LAB_LITELLM_BASE_URL and AIW_LAB_LITELLM_API_KEY from --env-file only, and refuses to
start when either name is set in the environment. Output lines hold counts and sha256
values only. A refusal exits 4, as a legacy StartRefusal does; the other exit codes follow
the legacy runner.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from aiw_scoring.engine_litellm import LiteLLMTransport
from aiw_scoring.engine_local_run import plan_local, run_local
from aiw_scoring.engine_rerun import RerunRefusal
from aiw_scoring.engine_saved import refusal
from aiw_scoring.hashes import digest
from aiw_scoring.step_scorer_prepare import ENV_NAMES, credentials
from aiw_scoring.step_scorer_start import StartRefusal, preflight, print_code_frames


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-root", required=True, type=Path)
    parser.add_argument("--run-name", required=True)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--sessions", required=True, type=Path)
    parser.add_argument("--env-file", required=True, type=Path)
    parser.add_argument("--resume", action="store_true")
    # Argon runs at concurrency 128 (owner rule): 128 sessions, one call each at a time.
    parser.add_argument("--max-workers", type=int, default=128)
    args = parser.parse_args(argv)
    try:
        try:
            wanted = json.loads(args.sessions.read_bytes())
        except (OSError, ValueError) as exc:
            raise RerunRefusal("engine_rerun_sessions_file", error=type(exc).__name__) from None
        plan = plan_local(args.runs_root, args.snapshot, wanted)
        print(json.dumps(dict(sessions=len(plan.config["sessions"]))), flush=True)
        if any(name in os.environ for name in ENV_NAMES):
            # credentials() lets an environment value override the file.
            raise StartRefusal("start_refused: credentials:environment_set")
        try:
            base, key = credentials(args.env_file)
        except (OSError, ValueError) as exc:
            raise StartRefusal(f"start_refused: credentials:{type(exc).__name__}") from None
        transport = LiteLLMTransport(base, key, preflight(base, key, plan.config["model"]))
        code, counts = run_local(
            plan,
            args.run_name,
            lambda _sid: transport,
            base_url_sha256=digest(base.encode()),
            resume=args.resume,
            max_workers=args.max_workers,
        )
    # The handlers repeat engine_rerun_description.main on purpose: scripts/ is not a
    # package, so the two CLIs share no module, and both keep the legacy exit codes.
    except RerunRefusal as exc:
        print(json.dumps(dict(refusal=str(exc), **exc.ids)), flush=True)
        return 4
    except StartRefusal as exc:
        print(json.dumps(dict(refusal=str(exc))), flush=True)
        return 4
    except ValueError as exc:
        print(json.dumps(refusal(exc)), flush=True)
        return 4
    except Exception as exc:
        print(json.dumps(dict(refusal="code_error", error=type(exc).__name__)), flush=True)
        print_code_frames(exc)
        return 3
    print(json.dumps(counts), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
