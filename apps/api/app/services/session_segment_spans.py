"""Match annotated spans to the original message."""

from itertools import groupby
import unicodedata


def _slipped(char: str) -> bool:
    return char == "�" or (unicodedata.category(char) in {"Cc", "Cn", "Co", "Cs", "Mn"} and char not in "\t\n\r")


def _slip_matches(text: str, runs: list[tuple[bool, str]]) -> set[tuple[int, int]]:
    """Distinct (start, end) matches of the runs, stopping after two. Each start carries its set of end positions."""
    wide = [not char.isascii() for char in text] + [False]
    matches, budget = set(), 20 * len(text) + 1000
    for start in range(len(text)):
        ends = {start}
        for slip, chars in runs:
            budget -= len(ends)
            if budget < 0:
                raise ValueError("ambiguous_match")  # Highly repeated text fails closed; the repair call can still return an exact span.
            ends = ({end + 1 for end in ends if wide[end]} | {end + 2 for end in ends if wide[end] and wide[end + 1]} if slip
                    else {end + len(chars) for end in ends if text.startswith(chars, end)})
            if not ends:
                break
        matches.update((start, end) for end in ends)
        if len(matches) > 1:
            break
    return matches


def span_bounds(text: str, span: str, cursor: int) -> tuple[int, int]:
    candidates = dict.fromkeys((span, unicodedata.normalize("NFC", span)))
    for candidate in candidates:
        start = text.find(candidate, cursor)
        if start >= 0:
            return start, start + len(candidate)
    # The model can emit a control or combining code point for a non-ASCII letter (L299 check).
    # Each slip run matches one or two non-ASCII message characters; the span must have exactly one
    # (start, end) match in the message, at or after the cursor.
    runs = [(slip, "".join(chars)) for slip, chars in groupby(unicodedata.normalize("NFC", span), key=_slipped)]
    if any(slip for slip, _ in runs) and any(not slip and chars.strip() for slip, chars in runs):
        matches = _slip_matches(text, runs)
        if len(matches) > 1:
            raise ValueError("ambiguous_match")
        if len(matches) == 1:
            if min(matches)[0] >= cursor:
                return min(matches)
            raise ValueError("before_previous_end")
    raise ValueError("before_previous_end" if any(candidate in text for candidate in candidates) else "not_in_message")
