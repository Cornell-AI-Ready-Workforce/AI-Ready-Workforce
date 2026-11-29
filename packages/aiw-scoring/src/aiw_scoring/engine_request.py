"""Build judge messages and the request body from a compiled rubric.

The bytes equal the legacy prepare messages (the removed step_scorer_prepare.prepare)
and the legacy request body (step_scorer_http.py:124-137) for the pinned judge
contract. Draft 13 keeps the draft 11 contract unchanged. This module reads no
files and calls no model. The caller passes effective facts: the task overlay
is applied and checked against the approved sheet, as legacy prepare does
before it fills the template.
"""

import json

from aiw_scoring.candidates import BUILDERS, render_block
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.rubric import RubricError
from aiw_scoring.rubric_schemas import wire_schema

# Owner lock L320: the effort never goes below the legacy judge value. The
# allowed values are the legacy CLI choices at or above it (step_scorer.py:413).
LEGACY_REASONING_EFFORT = "high"
REASONING_EFFORTS = ("high", "xhigh")


# Error messages are fixed codes; they never repeat an input value.
def _require_dimension(values, dimension):
    if dimension not in values:
        raise RubricError("unknown_dimension")
    return values[dimension]


def build_messages(rubric, dimension, facts, packet_text) -> list[dict]:
    """Fill the template once; placeholder text inside the facts or packet stays as is."""
    package = generate_prompts(rubric, facts)
    _require_dimension(package.instructions, dimension)
    # The legacy FACTS_SHEET serialization (the removed step_scorer_prepare.prepare).
    facts_sheet = (json.dumps(facts, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    candidates = None
    if dimension in package.templates:
        candidates = render_block(BUILDERS[package.builder](parse_packet(packet_text)["trace"]))
    content = package.render(dimension, facts_sheet=facts_sheet, packet=packet_text.encode("utf-8"),
                             candidates=candidates)
    return [{"role": "user", "content": content.decode("utf-8")}]


def build_request(
    rubric,
    dimension,
    messages,
    *,
    facts,
    model,
    reasoning_effort=LEGACY_REASONING_EFFORT,
    nonce,
) -> dict:
    """Return the body dict; its key order is part of the legacy wire bytes."""
    package = generate_prompts(rubric, facts)
    schema = _require_dimension(package.schemas, dimension)
    if dimension in package.wires:
        schema = package.wires[dimension]
    return request_body(
        dimension,
        messages,
        wire_schema(schema),
        model=model,
        reasoning_effort=reasoning_effort,
        nonce=nonce,
    )


def request_body(dimension, messages, wire, *, model, reasoning_effort, nonce) -> dict:
    """The one body builder: build_request and the S4 runner both send these bytes.

    ``wire`` is the dimension's wire schema. The effort rule holds for every body.
    """
    if reasoning_effort not in REASONING_EFFORTS:
        raise ValueError("reasoning_effort_not_allowed")
    return {
        "model": model,
        "messages": messages,
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": f"{dimension}_steps", "schema": wire, "strict": True},
        },
        "reasoning_effort": reasoning_effort,
        "metadata": {"nonce": nonce},
    }
