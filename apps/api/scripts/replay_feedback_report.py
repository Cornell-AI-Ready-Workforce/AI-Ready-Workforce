"""Plain-text measurements shared by the card replay and feedback chat harness."""
from collections import Counter
import re

from app.services.feedback_prose import _FILLER, _INSTRUCTION_START, sentences, balanced_quote_spans, without_quote_spans

REPORT_WORDS = (
    "hire", "hires", "hired", "hiring", "reject", "rejects", "rejected", "rejecting", "advance", "advanced",
    "confidence", "confident", "confidently", "score", "scores", "rubric", "rubrics", "candidate", "candidates", "level", "levels",
)
# Check the next two words after a form of "be"; count each sentence once.
_PASSIVE = re.compile(r"\b(?:am|is|are|was|were|be|been|being)\s+(?:\w+\s+)?\w+(?:ed|en)\b", re.I)


def replay_report(replies):
    replies = [without_quote_spans(reply, balanced_quote_spans(reply)) for reply in replies]
    measured = [sentence for reply in replies for sentence in sentences(reply)]
    counts = Counter(word.casefold() for reply in replies for word in re.findall(r"\b\w+\b", reply))
    within = sum(len(sentence.split()) <= (20 if _INSTRUCTION_START.search(sentence.strip('"“”')) else 25)
                 for sentence in measured)
    mean = sum(len(sentence.split()) for sentence in measured) / len(measured) if measured else 0
    share = f"{within / len(measured):.2%}" if measured else "n/a"
    return "\n".join([
        f"Replies: {len(replies)}", f"Sentences: {len(measured)}", f"Mean words per sentence: {mean:.2f}",
        f"Sentences within word limit: {within}/{len(measured)} ({share})",
        f"Passive-voice sentences (heuristic): {sum(bool(_PASSIVE.search(sentence)) for sentence in measured)}",
        f"Sentences with filler: {sum(bool(_FILLER.search(sentence)) for sentence in measured)}",
        "Word counts:", *(f"{word}: {counts[word]}" for word in REPORT_WORDS),
    ])
