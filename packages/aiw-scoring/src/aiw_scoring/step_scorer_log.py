"""Durable call journal, exclusive run ownership, and crash reconciliation."""

import fcntl
import json
import os
from contextlib import contextmanager

from aiw_scoring.step_context_contract_v6 import StartRefusal
from aiw_scoring.step_scorer_io import answer_path, sync_file


@contextmanager
def run_lock(out):
    try:
        out.mkdir(parents=True, exist_ok=True)
        fd = os.open(out / ".run.lock", os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as exc:
        raise StartRefusal(f"start_refused: run_lock:{type(exc).__name__}") from None
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise StartRefusal("run directory in use") from None
        yield
    finally:
        os.close(fd)


def validate_log(path):
    raw = path.read_bytes() if path.exists() else b""
    complete = raw.rfind(b"\n") + 1
    # Validate complete lines first. Only the final, unterminated write is repairable.
    for line in raw[:complete].splitlines():
        json.loads(line)
    return raw


def repair_tail(path):
    if not path.exists():
        return
    raw = validate_log(path)
    complete = raw.rfind(b"\n") + 1
    dropped = 0
    if complete != len(raw):
        try:
            json.loads(raw[complete:])
        except ValueError, UnicodeDecodeError:
            dropped = 1
        with path.open("r+b") as file:
            if dropped:
                file.truncate(complete)
            else:
                file.seek(0, os.SEEK_END)
                file.write(b"\n")
            file.flush()
            sync_file(file.fileno())
    print(f"dropped_incomplete_call_lines={dropped}", flush=True)


def call_rows(raw):
    """Collapse the completed-call receipt and its later verdict by call identity."""
    rows, offsets = [], {}
    for line in raw.splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        nonce = row.get("nonce")
        if nonce and nonce in offsets:
            rows[offsets[nonce]] = row
        else:
            if nonce:
                offsets[nonce] = len(rows)
            rows.append(row)
    return rows


def reconcile(runner, triples):
    path = runner.args.out / "calls.jsonl"
    rows = call_rows(path.read_bytes()) if path.exists() else []
    latest = {tuple(r.get(k) for k in ("session", "dimension", "repeat")): r for r in rows}
    for triple in triples:
        row = latest.get(triple)
        present = answer_path(runner.args.out, *triple).exists()
        if present and (row is None or row.get("result") != "accepted"):
            if row is None or row.get("result") != "completed":
                s, d, r = triple
                row = dict(
                    session=s,
                    dimension=d,
                    repeat=r,
                    usage={},
                    call_ms=0,
                    usage_status="unknown",
                    attempt_kind="reconciled",
                )
            runner.record(
                dict(row, result="accepted", validation="passed", errors=[], reconciled=True)
            )
        elif not present and row is not None and row.get("result") == "accepted":
            runner.record(
                dict(
                    row,
                    result="missing_answer",
                    errors=[dict(field="$run", error="missing_answer")],
                    reconciled=True,
                )
            )
