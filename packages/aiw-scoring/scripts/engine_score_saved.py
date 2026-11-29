"""Score enumerated saved answers with a named rubric; never call a judge."""

import argparse
import json
from pathlib import Path

from aiw_scoring.engine_saved import refusal, score_run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runs-root", required=True, type=Path)
    parser.add_argument("--source-run", required=True)
    parser.add_argument("--rubric", required=True, type=Path)
    parser.add_argument("--destination", required=True, type=Path)
    # L523: saved Description answers from a prompt without item 21 (des_off_topic).
    parser.add_argument("--prompt-predates-item-21", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = score_run(
            args.runs_root,
            args.source_run,
            args.destination,
            args.rubric,
            prompt_predates_item_21=args.prompt_predates_item_21,
        )
    except Exception as exc:
        print(json.dumps(refusal(exc)))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
