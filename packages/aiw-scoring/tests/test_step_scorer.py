"""Offline CLI contracts for dimension calls."""

import io

SESSIONS = ["00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"]
RATERS = ("argon", "codex", "fable", "opus")


class Response(io.BytesIO):
    status = 200


def calls(root):
    from aiw_scoring.step_scorer_log import call_rows

    return call_rows((root / "run/calls.jsonl").read_bytes())
