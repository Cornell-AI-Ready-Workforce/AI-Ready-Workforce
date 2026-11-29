"""Candidate save transactions: `deck_transaction_v1` and `output_transaction_v1`.

Each applies one batch atomically to the current canonical body and returns the
new canonical body. A refusal is a save error that carries the validator's rule
and location fields for the structured 409 response.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any

from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.output_html_rules import OutputHTMLValidationError
from app.repositories.sql_store_domains.workspace_errors import CandidateWorkspaceSaveError

# The save event `format` label of each transaction.
TRANSACTION_FORMATS = {"deck_transaction_v1": "deck_html_v1", "output_transaction_v1": "output_html_v1"}


def apply_transaction(save_type: str, content: Any, ops: Sequence[dict[str, Any]]) -> str:
    if save_type == "deck_transaction_v1":
        from app.core.deck_html_operations import apply_ops as apply_deck_ops

        try:
            return apply_deck_ops(content, ops).decode("utf-8")
        except DeckHTMLValidationError as exc:
            raise CandidateWorkspaceSaveError(
                f"deck_html_invalid:{exc.rule}",
                deck_error={"rule": exc.rule, "element_id": exc.element_id, "op_kind": exc.op_kind},
            ) from exc
    from app.core.output_html_operations import apply_ops as apply_output_ops

    try:
        return apply_output_ops(content, ops).decode("utf-8")
    except OutputHTMLValidationError as exc:
        # `detail` is the envelope's error string, so the location detail is `rule_detail`.
        raise CandidateWorkspaceSaveError(f"output_html_invalid:{exc.rule}", deck_error={
            "rule": exc.rule, "element_id": exc.element_id, "op_kind": exc.op_kind,
            "rule_detail": exc.detail, "hint": exc.hint,
        }) from exc


def transaction_element_ids(ops: Sequence[dict[str, Any]]) -> list[str]:
    """Distinct element IDs in operation order, inserted IDs included, never text."""
    def ids() -> Iterator[str]:
        for op in ops:
            yield from (op[key] for key in ("id", "after_id", "new_id") if key in op)
            yield from (cell["id"] for cell in op.get("cells", ()))

    return list(dict.fromkeys(ids()))
