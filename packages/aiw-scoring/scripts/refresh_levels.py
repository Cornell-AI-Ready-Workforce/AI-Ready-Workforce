"""Replace Discernment in the official levels CSV; preserve the other row bytes."""

import json
from pathlib import Path

from score_versions import ArgumentsInvalid, Parser, refusal

from aiw_scoring.refresh_levels import LevelsRefusal, refresh_levels


def main(argv=None):
    parser = Parser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--level-column", required=True,
                        help="Output name for the input draft13 column.")
    try:
        args = parser.parse_args(argv)
        result = refresh_levels(args.input, args.run, args.out, level_column=args.level_column)
    except ArgumentsInvalid:
        print(json.dumps(dict(refusal="refresh_levels_arguments_invalid")))
        return 2
    except LevelsRefusal as exc:
        print(json.dumps(dict(refusal=str(exc))))
        return 1
    except Exception as exc:
        print(json.dumps(refusal(exc)))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
