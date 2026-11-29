"""Compare two scoring output folders by file kind; print counts and sha256 values only.

usage: scoring_parity_compare.py LEFT RIGHT

Kinds:
  cells     derived/<session>/<dimension>.r<N>.json, sha256 of the file
  levels    level and lower_bound of each cell, sha256 of their canonical JSON
  receipts  config.json in the folder root, sha256 of the file
  requests  calls.jsonl rows per session and dimension, without the random nonce and the
            call_ms timing, sha256 of their canonical JSON
  other     every other file, sha256 of the file

Output lines are JSON: one line per item that differs or exists on one side only, then one
summary line per kind. An item names its session id, dimension and repeat when its path
holds them; any other path is shown only as the sha256 of the path. No line holds file
contents. Exit 0 when every kind is equal, 1 when an item differs or exists on one side
only, 2 when a folder or a file cannot be read.
"""

import hashlib
import json
import re
import sys
from pathlib import Path

from aiw_scoring.rubric import DIMENSIONS

KINDS = ("cells", "levels", "receipts", "requests", "other")
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
SESSION_FILE = re.compile(rf"(derived|answers)/({UUID})/([a-z_]+)\.r([0-9]+)\.json")
VOLATILE = ("nonce", "call_ms")
LEVEL_FIELDS = ("level", "lower_bound")


class ParityError(Exception):
    """A folder or file that cannot be read; the message is a fixed code."""


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def label(relative):
    """The printable identity of a file: session, dimension and repeat, or a path sha256."""
    match = SESSION_FILE.fullmatch(relative)
    if match and match[3] in DIMENSIONS:
        return dict(folder=match[1], session=match[2], dimension=match[3], repeat=int(match[4]))
    if relative in ("config.json", "calls.jsonl"):
        return dict(file=relative)
    return dict(path_sha256=sha256(relative.encode()))


def load_json(raw, code):
    try:
        return json.loads(raw)
    except ValueError:
        raise ParityError(code) from None


def request_rows(raw):
    """calls.jsonl rows grouped by session and dimension, in file order within a group."""
    groups = {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        row = load_json(line, "parity_calls_row_not_json")
        if not isinstance(row, dict):
            raise ParityError("parity_calls_row_not_object")
        key = (str(row.get("session")), str(row.get("dimension")))
        kept = {name: value for name, value in row.items() if name not in VOLATILE}
        groups.setdefault(key, []).append(kept)
    return groups


def request_label(session, dimension):
    if re.fullmatch(UUID, session) and dimension in DIMENSIONS:
        return dict(session=session, dimension=dimension)
    return dict(group_sha256=sha256(canonical([session, dimension])))


def inventory(folder):
    """{kind: {item key: (label, sha256)}} for one output folder."""
    root = Path(folder)
    if not root.is_dir():
        raise ParityError("parity_folder_missing")
    items = {kind: {} for kind in KINDS}
    for path in sorted(root.rglob("*")):
        if path.is_dir():
            continue
        if path.is_symlink() or not path.is_file():
            raise ParityError("parity_not_a_regular_file")
        relative = path.relative_to(root).as_posix()
        try:
            raw = path.read_bytes()
        except OSError:
            raise ParityError("parity_file_unreadable") from None
        match = SESSION_FILE.fullmatch(relative)
        if match and match[1] == "derived":
            items["cells"][relative] = (label(relative), sha256(raw))
            cell = load_json(raw, "parity_cell_not_json")
            levels = (
                {name: cell.get(name) for name in LEVEL_FIELDS} if isinstance(cell, dict) else None
            )
            items["levels"][relative] = (label(relative), sha256(canonical(levels)))
        elif relative == "config.json":
            items["receipts"][relative] = (label(relative), sha256(raw))
        elif relative == "calls.jsonl":
            for key, rows in request_rows(raw).items():
                items["requests"][key] = (request_label(*key), sha256(canonical(rows)))
        else:
            items["other"][relative] = (label(relative), sha256(raw))
    return items


def aggregate(entries):
    """One sha256 for a whole kind: the sorted item keys with their sha256 values."""
    return sha256(canonical(sorted([str(key), value] for key, (_, value) in entries.items())))


def compare(left, right):
    """(item lines, summary lines, all equal) for two inventories."""
    lines, summaries, same = [], [], True
    for kind in KINDS:
        a, b = left[kind], right[kind]
        counts = dict(equal=0, different=0, left_only=0, right_only=0)
        for key in sorted(a.keys() | b.keys(), key=str):
            if key in a and key in b:
                status = "equal" if a[key][1] == b[key][1] else "different"
            else:
                status = "left_only" if key in a else "right_only"
            counts[status] += 1
            if status == "equal":
                continue
            ident = (a.get(key) or b.get(key))[0]
            line = dict(kind=kind, status=status, **ident)
            line.update(left_sha256=a[key][1] if key in a else None)
            line.update(right_sha256=b[key][1] if key in b else None)
            lines.append(line)
        same = same and counts["equal"] == len(a.keys() | b.keys())
        summaries.append(
            dict(kind=kind, **counts, left_sha256=aggregate(a), right_sha256=aggregate(b))
        )
    return lines, summaries, same


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(json.dumps(dict(refusal="parity_usage")))
        return 2
    try:
        left, right = inventory(args[0]), inventory(args[1])
    except ParityError as exc:
        print(json.dumps(dict(refusal=str(exc))))
        return 2
    lines, summaries, same = compare(left, right)
    for line in lines + summaries:
        print(json.dumps(line))
    return 0 if same else 1


if __name__ == "__main__":
    raise SystemExit(main())
