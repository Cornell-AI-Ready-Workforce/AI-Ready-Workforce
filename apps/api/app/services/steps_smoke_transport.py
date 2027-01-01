"""The steps_v1 judge and card transport of AIW_MODEL_PROVIDER=smoke: fixed replies and no network call.

open_steps_transport returns it only when the deployment sets the smoke provider outside a
production runtime; it refuses smoke in production, also on a synthetic staging tier. The engine, the score
record, the served cards and the debrief run as for a live score; only the replies are fixed.
Each reply depends only on its request body, so the same session always gets the same levels
and cards.

The judge reply uses empty lists, no flag, certainty 1 and des_writes "no". A row schema gets
one neutral row per act in the request's candidates block: false booleans and empty lists.
The rubric then gives each dimension level 1. The engine validates the reply; a schema constraint
violation follows its normal invalid_answer path. A schema type the builder cannot answer or a
malformed candidates block fails with an explicit named error.
The card reply writes one did-well line for each did-well step, quoting the first 3 to 5 word
characters of the step's first act (no quote when the act has no such span), and the next step.
The apps/api steps tests use the same replies as their fake gateways. The card reply
copies good_answer of the package card fixture (packages/aiw-scoring/tests/cards_b_fixture.py),
which apps/api cannot import. The batch review keeps every submitted praise line and ordinary
tip. Disclosure tips stay outside review.

The transport makes no gateway call, so it keeps no call records and the job writes no llm_calls
row. Its route names the smoke evaluator, so no smoke record names a live model.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from aiw_scoring.engine_api import Response

from app.services.steps_stream import CARD_SCHEMA, REVIEW_SCHEMA

SMOKE_ROUTE = "smoke-evaluator-v1"
# card writer B refuses a short part of a line (cards_b_checks MIN_QUOTE) and a quote with an email or URL;
# a span of word characters holds neither.
QUOTE = re.compile(r"\w{3,5}")
SCHEMA_UNSUPPORTED = "steps_smoke_schema_unsupported"


def _empty_value(schema: dict) -> Any:
    if not isinstance(schema, dict):
        raise RuntimeError(SCHEMA_UNSUPPORTED)
    if "enum" in schema:
        values = schema["enum"]
        if not values:
            raise RuntimeError(SCHEMA_UNSUPPORTED)
        if None in values:
            return None
        if "no" in values:
            return "no"
        return values[0]
    kind = schema.get("type")
    if isinstance(kind, list) and "null" in kind:
        return None
    if kind == "object":
        return {key: _empty_value(value) for key, value in schema["properties"].items()}
    if kind == "array":
        return []
    if kind == "string":
        return ""
    if kind == "boolean":
        return False
    if kind == "integer":
        return 0
    if kind == "null":
        return None
    raise RuntimeError(SCHEMA_UNSUPPORTED)


def _candidate_ids(request: dict) -> list[str]:
    # The engine appends this block after the packet. Ignore any lookalike inside the packet.
    _prefix, opening, remainder = request["messages"][0]["content"].rpartition("\n<candidates>\n")
    block, closing, _suffix = remainder.partition("\n</candidates>")
    if not opening or not closing:
        raise RuntimeError("steps_smoke_candidates_invalid")
    if block == "none":
        return []
    rows = [line.partition(":") for line in block.splitlines()]
    ids = [act for act, _separator, _titles in rows]
    if (any(not separator for _act, separator, _titles in rows) or len(ids) != len(set(ids))
            or any(re.fullmatch(r"[MARFDS]\d+", act) is None for act in ids)):
        raise RuntimeError("steps_smoke_candidates_invalid")
    return ids


def judge_answer(body: bytes) -> Response:
    """A schema-built neutral answer, including every row the request requires."""
    try:
        request = json.loads(body)
        schema = request["response_format"]["json_schema"]["schema"]
        answer = _empty_value(schema)
        if "dis_rows" in answer:
            row_schema = schema["properties"]["dis_rows"]["items"]
            answer["dis_rows"] = [{**_empty_value(row_schema), "act": act} for act in _candidate_ids(request)]
    except (KeyError, TypeError, ValueError):
        raise RuntimeError(SCHEMA_UNSUPPORTED) from None
    return _reply(answer)


def card_answer(body: bytes) -> Response:
    """One writer answer or the neutral review of the whole report."""
    request = json.loads(body)
    schema = request.get("response_format", {}).get("json_schema", {}).get("name")
    if schema not in (CARD_SCHEMA, REVIEW_SCHEMA):
        raise RuntimeError(SCHEMA_UNSUPPORTED)
    user = request["messages"][1]["content"]
    data = json.loads(user.split("\n## Evidence\n", 1)[1].rsplit("\n## Task\n", 1)[0])
    if schema == REVIEW_SCHEMA:
        return _reply({
            "praise": [dict(step_id=line["step_id"], verdict="action", evidence=None,
                            observation=None, replacement_why=None)
                       for card in data["cards"] for line in card["did_well"]],
            "tips": [dict(step_id=tip["step_id"], verdict="keep", replacement=None)
                     for card in data["cards"] if (tip := card["next_step"]) is not None
                     and tip["step_id"] not in ("dil_5", "dil_10")],
            "priority": None,
        })
    acts, steps = {act["id"]: act for act in data["acts"]}, {step["step_id"]: step for step in data["steps"]}
    did_well = []
    for step_id in data["did_well_steps"]:
        act_id = (steps[step_id]["acts"] or [None])[0]
        quote = QUOTE.search(acts[act_id]["person_text"] or "") if act_id else None
        did_well.append(dict(step_id=step_id, act_id=act_id, line="You did this.", quote=quote and quote.group(),
                             why="It helped the work."))
    step = data["next_step"]
    card = dict(did_well=did_well, next_step=None if step is None else dict(
        step_id=step["step_id"], line="Do this next.", act_id=None, quote=None, why="It could help the work.",
        try_message=None if step["step_id"] in ("dil_5", "dil_10") else
        "Check the plan against the request."))
    return _reply({"card": card, "review_conflicts": []})


def _reply(answer: dict[str, Any]) -> Response:
    return Response(200, json.dumps({"choices": [{"message": {"content": json.dumps(answer)}}]}).encode())


class SmokeStepsTransport:
    """The engine Transport of one call site: ``purpose`` steps_judge or steps_cards picks the reply.

    send is thread-safe: it keeps no state.
    """

    def __init__(self, purpose: str) -> None:
        self.route = SMOKE_ROUTE
        self._answer: Callable[[bytes], Response] = {"steps_judge": judge_answer, "steps_cards": card_answer}[purpose]

    def records(self) -> tuple[()]:
        return ()

    def sleep(self, seconds: float) -> None:
        """The engine's backoff wait. A valid fixed reply needs no retry, so nothing waits."""

    def send(self, body: bytes) -> Response:
        return self._answer(body)
