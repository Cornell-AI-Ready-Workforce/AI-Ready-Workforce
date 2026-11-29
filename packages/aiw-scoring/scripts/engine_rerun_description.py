"""Re-run one dimension on pinned saved packets (L523, L673).

Builds and K1-checks every request first, then writes <runs-root>/<run-name>. A real run
reads AIW_LAB_LITELLM_BASE_URL and AIW_LAB_LITELLM_API_KEY from --env-file (environment
values override), as the legacy runner does. --dry-run sends each session's saved source
Description answer, or explicit --stub-answers, through a stub and reads no credentials.
counts, session ids and sha256 values only. A refusal exits 4, as a legacy StartRefusal
does; the other exit codes follow the legacy runner.
"""

# L673 example, from the repository root. Set each variable to your own folder or name first:
# REFRESH_INPUTS holds the source run SOURCE_RUN, packets/, sessions.txt and manifest.json;
# REFRESH_FULL holds the run FULL_RUN whose config.json adds sources; REFRESH_OUT is new;
# LAB_ENV_FILE is the lab LiteLLM credentials file; LEVELS_CSV is the official levels CSV.
# SSL_CERT_FILE=/etc/ssl/cert.pem uv run --offline --frozen --extra dev python \
#   packages/aiw-scoring/scripts/engine_rerun_description.py \
#   --runs-root "$REFRESH_INPUTS" --source-run "$SOURCE_RUN" \
#   --additional-source-config "$REFRESH_FULL/$FULL_RUN/config.json" \
#   --packets "$REFRESH_INPUTS/packets" --sessions "$REFRESH_INPUTS/sessions.txt" \
#   --rubric packages/aiw-scoring/src/aiw_scoring/schemas/rubrics/study1-draft15.json \
#   --dimension discernment --run-name "$RUN_NAME" --output-root "$REFRESH_OUT" \
#   --env-file "$LAB_ENV_FILE" --max-workers 128
# Resume: repeat that command with --resume. The model and effort are not options.
# uv run --offline --frozen --extra dev python \
#   packages/aiw-scoring/scripts/score_versions.py build \
#   --saved "$REFRESH_OUT/$RUN_NAME/scored" --runs-root "$REFRESH_OUT" \
#   --version-label recovery_day_v3 --order-rule cohort_rotation \
#   --manifest "$REFRESH_INPUTS/manifest.json" --engine-sha "$(git rev-parse --short=12 HEAD)" \
#   --family-id "${RECOVERY_DAY_FAMILY_ID:?Set RECOVERY_DAY_FAMILY_ID}" --out "$REFRESH_OUT/chunks"
# uv run --offline --frozen --extra dev python packages/aiw-scoring/scripts/refresh_levels.py \
#   --input "$LEVELS_CSV" \
#   --run "$REFRESH_OUT/$RUN_NAME/scored" --level-column level \
#   --out "$REFRESH_OUT/official_levels.csv"

import argparse
import json
import sys
from pathlib import Path

from aiw_scoring.engine_litellm import LiteLLMTransport
from aiw_scoring.engine_rerun import RerunRefusal, plan_rerun
from aiw_scoring.engine_rerun_run import run_rerun, saved_answer_stubs
from aiw_scoring.engine_rerun_sources import plan_sources
from aiw_scoring.engine_saved import refusal
from aiw_scoring.hashes import digest
from aiw_scoring.step_scorer_io import read_sessions
from aiw_scoring.step_scorer_prepare import credentials
from aiw_scoring.step_scorer_start import StartRefusal, preflight, print_code_frames


def positive(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-root", required=True, type=Path)
    parser.add_argument("--source-run", required=True)
    parser.add_argument("--rubric", required=True, type=Path)
    parser.add_argument("--dimension", choices=("description", "discernment"),
                        default="description")
    parser.add_argument("--additional-source-config", action="append", type=Path, default=[])
    parser.add_argument("--output-root", type=Path)
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--stub-answers", type=Path)
    parser.add_argument("--run-name", required=True)
    parser.add_argument("--sessions", type=Path)
    parser.add_argument("--packets", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-workers", type=positive, default=128)
    args = parser.parse_args(argv)
    try:
        if args.stub_answers is not None and not args.dry_run:
            raise RerunRefusal("engine_rerun_stub_requires_dry_run")
        if not args.plan_only and args.dry_run == (args.env_file is not None):
            raise RerunRefusal("engine_rerun_env_file_xor_dry_run")
        try:
            wanted = None if args.sessions is None else read_sessions(args.sessions)
        except (OSError, ValueError) as exc:
            raise RerunRefusal("engine_rerun_sessions_file", error=type(exc).__name__) from None
        if args.dimension == 'description' and not args.additional_source_config:
            plan = plan_rerun(args.runs_root, args.source_run, args.rubric,
                              sessions=wanted, packets=args.packets)
        else:
            plan = plan_sources(args.runs_root, args.source_run, args.rubric, sessions=wanted,
                                packets=args.packets, dimension=args.dimension,
                                additional=args.additional_source_config)
        summary = dict(k1=plan.k1, sessions=len(plan.config["sessions"]))
        if args.dimension == 'discernment':
            summary['kept_requests'] = dict(checked=3 * len(plan.messages),
                                            equal=3 * len(plan.messages), different=0)
        print(json.dumps(summary), flush=True)
        if args.plan_only:
            return 0
        if args.dry_run:
            transport_for, route = saved_answer_stubs(plan, args.stub_answers), None
        else:
            try:
                base, key = credentials(args.env_file)
            except (OSError, ValueError) as exc:
                raise StartRefusal(f"start_refused: credentials:{type(exc).__name__}") from None
            transport = LiteLLMTransport(base, key, preflight(base, key, plan.config["model"]))
            transport_for, route = (lambda _sid: transport), digest(base.encode())
        code, counts = run_rerun(
            plan,
            args.run_name,
            transport_for,
            dry_run=args.dry_run,
            base_url_sha256=route,
            resume=args.resume,
            max_workers=args.max_workers,
            output_root=args.output_root,
        )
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
