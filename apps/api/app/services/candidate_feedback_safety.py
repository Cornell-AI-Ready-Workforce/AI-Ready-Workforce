"""Candidate-feedback copy safety shared by scoring and debrief surfaces."""

from __future__ import annotations

import re

_EMAIL_RE = re.compile(
    r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b",
    flags=re.IGNORECASE,
)
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", flags=re.IGNORECASE)


def quote_is_admissible(text: str) -> bool:
    """L91 permits these words only inside a separately verified exact quote."""
    from app.services.feedback_prose import without_hidden_markup
    checked = without_hidden_markup(text)
    return not (_EMAIL_RE.search(checked) or _URL_RE.search(checked))
