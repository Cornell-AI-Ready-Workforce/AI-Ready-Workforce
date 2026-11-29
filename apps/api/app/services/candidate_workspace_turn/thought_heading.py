"""The latest usable thought-summary heading in one call's streamed reasoning text (L530).

Gemini thought summaries arrive as parts that each start with a bold heading line. A heading
counts only as a whole line ``**...**`` at the start of a part, with its line ended, so inline
bold and a heading still arriving are skipped.
"""

from __future__ import annotations

import re

MAX_HEADING_CHARS = 160
_HEADING_LINE = re.compile(r"\*\*(?P<inner>(?:(?!\*\*).)+)\*\*")
# Study 1 labels: "My Thought(s)( Process)( Summary)" alone, or before on/for/regarding/about/in or a colon;
# and the suffixes " - My Thought Process", ": My Thought Process" and ": A Thought Process".
_PREFIX = re.compile(r"^My Thoughts?(?: Process)?(?: Summary)?(?:(?: (?:on|for|regarding|about|in) (?:the )?|:)|$)",
                     re.IGNORECASE)
_SUFFIX = re.compile(r"(?: -|:) (?:My|A) Thought Process$", re.IGNORECASE)
# L307: every entry comes from a real output; each restated the summarizer's own task.
_META_LEAKS = frozenset({"responding to the request", "responding to your request"})


def _usable(inner: str) -> str | None:
    if inner.rstrip().endswith(":"):  # a sub-heading such as "Constraint Checklist:"
        return None
    heading = _PREFIX.sub("", _SUFFIX.sub("", inner.strip(), count=1), count=1).strip()
    words = len(heading.split())
    if not 2 <= words <= 12 or len(heading) > MAX_HEADING_CHARS or heading.casefold() in _META_LEAKS:
        return None
    return heading


def latest_heading(reasoning: str) -> str | None:
    """Return the last usable heading; an unusable later heading keeps the one before it."""
    lines = reasoning.split("\n")
    heading = None
    # The last item has no line end yet, so it cannot hold a complete heading line.
    for index, line in enumerate(lines[:-1]):
        if index and lines[index - 1].strip():
            continue
        match = _HEADING_LINE.fullmatch(line.strip())
        if match:
            heading = _usable(match["inner"]) or heading
    return heading
