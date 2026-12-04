"""Refused Assistant writes: the sanitized code compilation and apply share, the model-facing
output refusal fields, and the candidate output message."""

from __future__ import annotations

from typing import Any

from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.formats.output_html_v1 import OutputContentError
from app.content.formats.spec import FormatError
from app.content.output_html_rules import RULES, OutputHTMLValidationError
from app.core.output_html import parse_output

GENERIC_REFUSAL: str = RULES["refusals"]["generic"]
# DESIGN.md § Files, editing, and selection (H27). Only rules a candidate can trigger by typing,
# pasting, a toolbar action, a save beside a parallel revision or a scoped Assistant request
# have their own message; every other rule (css_*, svg_*, color_literal, slide_*, notes_*,
# structure, span and size rules, attribute_size) gets the generic message (owner decision).
# The sentences live in the shared rule table, which the browser reads too.
OUTPUT_REFUSAL_MESSAGES: dict[str, str] = RULES["refusals"]["messages"]


def output_refusal_message(rule: str) -> str:
    """The candidate-facing message for a refused output change."""
    return OUTPUT_REFUSAL_MESSAGES.get(rule, GENERIC_REFUSAL)


# The contract refusals that assistant_write_code names.
CONTRACT_REFUSALS = (DeckHTMLValidationError, FormatError, OutputHTMLValidationError)


def assistant_write_code(exc: DeckHTMLValidationError | FormatError | OutputHTMLValidationError, content: Any = None) -> str:
    """Decks and outputs name the contract rule and its element, so the model can retry.

    Given the refused body, an output refusal also collects up to 10 further violations,
    so one retry can fix them all; only a refusal pays for the second parse."""
    if isinstance(exc, DeckHTMLValidationError):
        return f"deck_contract_violation:{exc.rule}; element_id={exc.element_id}"
    if isinstance(exc, OutputHTMLValidationError):
        return f"output_contract_violation:{exc.rule}; element_id={exc.element_id}"
    if isinstance(exc, OutputContentError):
        if content is not None:
            try:
                parse_output(content, collect=True)
            except OutputHTMLValidationError as collected:
                if collected.rule == exc.error.rule:
                    exc.error.violations = collected.violations
        return f"output_contract_violation:{exc.error.rule}; element_id={exc.error.element_id}"
    return str(exc)


def output_refusal_fields(exc: BaseException | None) -> dict[str, Any]:
    """The model-facing fields of the output refusal behind a change-set error, found
    through its causes: the rule, its location fields and the further violations."""
    while exc is not None:
        error = exc.error if isinstance(exc, OutputContentError) else exc
        if isinstance(error, OutputHTMLValidationError):
            return {"rule": error.rule, **_location(error.diagnostic()),
                    "violations": [{"rule": item["rule"], **_location(item)} for item in error.violations]}
        exc = exc.__cause__
    return {}


def _location(diagnostic: dict[str, Any]) -> dict[str, Any]:
    # The HTTP 409 names `detail` rule_detail (output-html-v1.md § Edits); the model reads the same names.
    return {"element_id": diagnostic["element_id"], "rule_detail": diagnostic["detail"], "hint": diagnostic["hint"]}
