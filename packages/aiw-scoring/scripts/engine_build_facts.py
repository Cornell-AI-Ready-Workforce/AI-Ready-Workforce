"""Write the effective scorer facts file of one v2 facts sheet (facts-scope F5, L499).

The binding of a scenario pins the written file as its approved sheet. Each --calculation
CALC_ID=FIELD maps one calculation of the sheet to a top-level field; there is no default
map. With no --calculation the file has no calculation fields, and its binding has no
"calculations" key (L517). Prints the file sha256 (the approved pin) and the
effective_sha256 as JSON. A refusal prints a fixed code and exits 1.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

from aiw_scoring.engine_facts import build_effective_facts, effective_sha256, facts_file_bytes
from aiw_scoring.rubric import RubricError, read_json


class Refusal(ValueError):
    pass


def calculation_map(pairs):
    result = {}
    for pair in pairs:
        calc_id, sep, field = pair.partition("=")
        if not sep or not calc_id or not field:
            raise Refusal("facts_calculation_map_invalid")
        if calc_id in result:
            raise Refusal("facts_calculation_id_duplicate")
        result[calc_id] = field
    return result


def read(path):
    try:
        return read_json(Path(path).read_bytes())
    except RubricError:
        # read_json names the duplicate keys it finds.
        raise Refusal("facts_json_invalid") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sheet", required=True, type=Path)
    parser.add_argument("--overlay", required=True, type=Path)
    parser.add_argument("--calculation", action="append", default=[], metavar="CALC_ID=FIELD")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        mapping = calculation_map(args.calculation)
        facts = build_effective_facts(read(args.sheet), read(args.overlay), mapping)
    except ValueError as exc:
        print(json.dumps(dict(refusal=exc.args[0])))
        return 1
    raw = facts_file_bytes(facts)
    args.out.write_bytes(raw)
    report = dict(
        out=str(args.out),
        sha256=hashlib.sha256(raw).hexdigest(),
        effective_sha256=effective_sha256(facts),
    )
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
