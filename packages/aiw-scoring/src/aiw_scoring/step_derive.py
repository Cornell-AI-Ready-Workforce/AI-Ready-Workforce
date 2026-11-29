"""Steps version 6 derivation for the lab rerun and score-version builds; dimension order."""

from typing import Any

DIMENSIONS = ("delegation", "description", "discernment", "diligence")


def derive(
    dimension: str,
    d: dict[str, Any],
    facts: dict[str, Any],
    final_count: int,
    steps_version: int = 6,
    context: dict | None = None,
) -> dict:
    """Steps version 6 answers and level from the draft_11 rules; other versions are refused."""
    if steps_version != 6:
        raise ValueError("unsupported steps version")
    from aiw_scoring.step_join_v6 import derive_v6

    # Legacy steps version 6 derivations ran the draft_11 rules.
    return derive_v6(dimension, d, facts, final_count, context, scorer="draft_11")
