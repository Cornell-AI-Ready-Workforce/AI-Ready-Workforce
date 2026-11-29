"""Per-session request equality for the three saved official dimensions."""

import json
from functools import cache

from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS, SCHEMAS, load_rubric


@cache
def source_rubric():
    return load_rubric(SCHEMAS / "study1-draft13.json")


def kept_requests(spec, source, sid, packet, facts):
    from aiw_scoring.engine_rerun import RerunRefusal

    result = {}
    for dim in DIMENSIONS:
        if dim == "discernment":
            continue
        def build(rubric, dim=dim):
            messages = build_messages(rubric, dim, facts, packet)
            body = build_request(rubric, dim, messages, facts=facts, model=source["model"],
                                 reasoning_effort=source["reasoning_effort"], nonce="")
            return digest(json.dumps(body).encode())

        recorded = source["sha256"].get(f"{dim}_requests", {}).get(sid)
        expected = build(source_rubric()) if recorded is None else recorded
        actual = build(spec)
        if actual != expected:
            raise RerunRefusal("engine_rerun_kept_request_mismatch", session=sid,
                               expected=expected, request=actual)
        result[dim] = dict(sha256=actual, recorded=recorded is not None)
    return result
