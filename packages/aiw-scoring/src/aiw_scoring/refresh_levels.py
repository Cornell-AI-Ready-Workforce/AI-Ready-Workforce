"""Replace only the Discernment cells of the official levels CSV, preserving other row bytes."""

import csv
import io
import json
import re
from pathlib import Path

from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS
from aiw_scoring.saved_inputs import safe_path
from aiw_scoring.score_versions_build import saved_receipt, write_file
from aiw_scoring.score_versions_pins import package_draft15


class LevelsRefusal(ValueError):
    """A fixed code with no participant values."""


def records(raw):
    stream = io.StringIO(raw.decode("utf-8"), newline="")
    reader = csv.reader(stream)
    result = []
    while True:
        start = stream.tell()
        try:
            values = next(reader)
        except StopIteration:
            break
        result.append((values, stream.getvalue()[start:stream.tell()].encode()))
    return result


def boolean(value):
    if value.lower() not in ("true", "false", "0", "1"):
        raise LevelsRefusal("refresh_levels_csv_invalid")
    return value.lower() in ("true", "1")


def refresh_levels(source, run, output, *, level_column):
    source, run, output = Path(source), Path(run), Path(output)
    sidecar = output.with_suffix(output.suffix + ".receipt.json")
    if output.exists() or sidecar.exists():
        raise LevelsRefusal("refresh_levels_output_exists")
    if not re.fullmatch(r"[a-z][a-z0-9_]*", level_column):
        raise LevelsRefusal("refresh_levels_column_invalid")
    package = package_draft15()
    receipt = saved_receipt(run, package)
    rows = records(safe_path(source).read_bytes())
    if not rows or len(set(rows[0][0])) != len(rows[0][0]):
        raise LevelsRefusal("refresh_levels_csv_invalid")
    header, raw_header = rows[0]
    required = {"session_id", "dimension", "draft13", "lower_bound"}
    if not required <= set(header):
        raise LevelsRefusal("refresh_levels_csv_invalid")
    if level_column in set(header) - {"draft13"}:
        raise LevelsRefusal("refresh_levels_column_conflict")
    # Replace one CSV token so header quoting, other cells and line endings stay intact.
    tokens = list(re.finditer(rb'(?:^|,)("(?:[^"]|"")*"|[^,\r\n]*)', raw_header))
    start, end = tokens[header.index("draft13")].span(1)
    replacement = level_column.encode()
    if raw_header[start:end].startswith(b'"'):
        replacement = b'"' + replacement + b'"'
    raw_header = raw_header[:start] + replacement + raw_header[end:]
    parsed = []
    for values, raw in rows[1:]:
        if len(values) != len(header):
            raise LevelsRefusal("refresh_levels_csv_invalid")
        parsed.append((dict(zip(header, values, strict=True)), raw))
    sessions = {row["session_id"] for row, _ in parsed}
    if sessions - set(receipt["sessions"]):
        raise LevelsRefusal("refresh_levels_discernment_missing")
    if set(receipt["sessions"]) - sessions:
        raise LevelsRefusal("refresh_levels_extra_session")
    seen, changed, transitions, chunks = set(), 0, [[0] * 5 for _ in range(5)], [raw_header]
    for row, raw in parsed:
        sid, dim = row["session_id"], row["dimension"]
        if dim not in DIMENSIONS or (sid, dim) in seen:
            raise LevelsRefusal("refresh_levels_csv_invalid")
        seen.add((sid, dim))
        try:
            cell = json.loads(safe_path(run / "derived" / sid / f"{dim}.r1.json").read_bytes())
        except OSError:
            raise LevelsRefusal("refresh_levels_discernment_missing" if dim == "discernment"
                                else "refresh_levels_kept_result_missing") from None
        level, lower = cell.get("level"), cell.get("lower_bound")
        if type(level) is not int or not 1 <= level <= 5 or type(lower) is not bool:
            raise LevelsRefusal("refresh_levels_result_invalid")
        try:
            old = float(row["draft13"])
        except ValueError:
            raise LevelsRefusal("refresh_levels_csv_invalid") from None
        if old not in (1, 2, 3, 4, 5):
            raise LevelsRefusal("refresh_levels_csv_invalid")
        differs = (old, boolean(row["lower_bound"])) != (level, lower)
        if dim != "discernment":
            if differs:
                raise LevelsRefusal("refresh_levels_kept_row_changed")
            chunks.append(raw)
            continue
        transitions[int(old) - 1][level - 1] += 1
        changed += differs
        if not differs:
            chunks.append(raw)
            continue
        row["draft13"] = str(float(level)) if "." in row["draft13"] else str(level)
        prior = row["lower_bound"]
        row["lower_bound"] = (str(int(lower)) if prior in ("0", "1") else
                              str(lower).upper() if prior.isupper() else
                              str(lower).lower() if prior.islower() else str(lower))
        stream = io.StringIO(newline="")
        csv.writer(stream, lineterminator="\r\n" if raw.endswith(b"\r\n") else "\n").writerow(
            [row[key] for key in header])
        chunks.append(stream.getvalue().encode())
    if len(seen) != len(sessions) * len(DIMENSIONS):
        raise LevelsRefusal("refresh_levels_csv_invalid")
    raw = b"".join(chunks)
    run_raw = safe_path(run.parent / "config.json").read_bytes()
    if digest(run_raw) != receipt["source_config_sha256"]:
        raise LevelsRefusal("refresh_levels_run_changed")
    config = json.loads(run_raw)
    if config.get("dry_run") is not False:
        raise LevelsRefusal("refresh_levels_run_not_real")
    code = config["code"]
    metadata = dict(rows=len(parsed), changed=changed, old_by_new=transitions, sha256=digest(raw),
                    engine_sha=code["git_head"], pins=dict(package.pins),
                    input_sha256=digest(source.read_bytes()),
                    run_config_sha256=digest((run / "config.json").read_bytes()),
                    level_column=level_column)
    write_file(output, raw)
    write_file(sidecar, (json.dumps(metadata, sort_keys=True, indent=2) + "\n").encode())
    return {key: metadata[key] for key in ("rows", "changed", "old_by_new", "sha256")}
