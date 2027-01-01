"""The words a person edit added: changed_words reads the unified diff body of one edit.

It feeds the person_text of an R person_edit act in the writer B data block (cards_b_data).
A quote of that act must be a span of person_text, so a word this module credits by mistake
can become a quote of words the person did not write, while a quote of an uncredited word
fails quote_field. When attribution is uncertain, it credits less.
"""

import difflib
import re
from collections import Counter
from itertools import groupby

# The most added x removed line pairs that changed_words compares (500 x 500). Above it,
# changed_words credits no word, so a large edit costs nothing and attributes nothing.
PAIR_CAP = 250_000
# Punctuation stripped from both ends of a word before words compare.
EDGE = ".,;:!?\"'()"
SENTENCE_BREAK = re.compile(r"(?<=[.!?])(?=\s)")
TOKEN = re.compile(r"\w+|[^\w\s]")


def feedback_edit_words(before: str, after: str) -> str:
    """Apply the card writer's authorship check to the chat reader's document text."""
    return feedback_edit_evidence(before, after)[0]


def feedback_edit_evidence(before: str, after: str) -> tuple[str, list[str]]:
    """Changed text for the reader and retained phrases for local quote checks."""
    diff = difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=1)
    lines = list(diff)[2:]
    words = changed_words(lines) or ""
    return words, retained_phrases(lines) if words else []


def retained_phrases(lines) -> list[str]:
    """Identify spans carried over in a replacement, without cutting new statements.

    Keep only text visible in the new revision. A repeated value in an unchanged
    line elsewhere supplies no evidence against the person who added it here.
    """
    retained = []
    removed = []
    for sign, group in groupby(lines, key=lambda line: line[:1]):
        if sign == "-":
            removed = [line[1:] for line in group]
        elif sign == "+" and removed:
            after = "\n".join(line[1:] for line in group)
            old = TOKEN.findall("\n".join(removed).casefold())
            tokens = list(TOKEN.finditer(after))
            new = [token[0].casefold() for token in tokens]
            for _, start, size in difflib.SequenceMatcher(None, old, new).get_matching_blocks():
                if size >= 2:
                    retained.append(after[tokens[start].start() : tokens[start + size - 1].end()])
        else:
            removed = []
    return retained


def diff_spans(body: str) -> dict[str, list[str]]:
    """Contiguous runs on either side of a diff, for exact quote validation."""
    parts: dict[str, list[str]] = {"added": [], "removed": []}
    for sign, lines in groupby(body.splitlines(), key=lambda line: line[:1]):
        if sign in ("+", "-"):
            key = "added" if sign == "+" else "removed"
            parts[key].append("\n".join(line[1:] for line in lines))
    return parts


def _word(word) -> str:
    """One word as changed_words compares it: edge punctuation stripped, case-folded."""
    return word.strip(EDGE).casefold() or word


def _words(line) -> list[str]:
    return [_word(word) for word in line.split()]


def _bag(line) -> set[tuple[str, int]]:
    """The words of one line as a set in which the n-th repeat of a word is its own member."""
    seen = Counter()
    bag = set()
    for word in _words(line):
        bag.add((word, seen[word]))
        seen[word] += 1
    return bag


def _kept(old, line) -> list[str]:
    """The added side of every insert and replace in a word-level diff of old and line."""
    words = list(re.finditer(r"\S+", line))
    new = [_word(w[0]) for w in words]
    matcher = difflib.SequenceMatcher(None, _words(old), new, autojunk=False)
    return [
        line[words[j1].start() : words[j2 - 1].end()]
        for tag, _, _, j1, j2 in matcher.get_opcodes()
        if tag in ("replace", "insert")
    ]


def _partner(piece, bags, index, used) -> int | None:
    """The unused removed line that shares the most words with piece, repeats counted, among
    those whose shared words are at least half of the shorter of the two; the nearest to
    index on a tie. None when no removed line qualifies."""
    bag = _bag(piece)
    shared = {k: len(bag & other) for k, other in enumerate(bags) if k not in used}
    fit = [k for k, count in shared.items() if 2 * count >= min(len(bag), len(bags[k]))]
    return max(fit, key=lambda k: (shared[k], -abs(k - index)), default=None)


def changed_words(lines) -> str | None:
    """The words a person edit added or replaced, one span per change.

    Words compare case-folded with edge punctuation stripped (_word). An added line whose
    exact text is a removed line anywhere in the diff moved and adds nothing. Every other
    added line pairs with the removed line, anywhere in the diff, that shares the most words
    with it (see _partner); with no such line, it is all new. A word-level difflib diff of
    the pair keeps the added side of every insert and replace. A kept span of 2 or more
    words then pairs again with an unused removed line, pass after pass, until no piece
    changes, so a join keeps only the words the person added. Each pass that changes a
    piece uses at least one removed line, so the loop ends within len(removed) + 1 passes.
    Exclude intact sentences even when a line changed too much to find a partner.
    After the passes, a kept span whose words all occur in the removed lines is dropped
    (fail closed). None when nothing was added, and above PAIR_CAP added x removed line
    pairs, where no word is credited.
    """
    removed = [line[1:] for line in lines if line.startswith("-")]
    gone = set(removed)
    added = [line[1:] for line in lines if line.startswith("+") and line[1:] not in gone]
    if len(added) * len(removed) > PAIR_CAP:
        return None
    bags = [_bag(line) for line in removed]
    known = {word for line in removed for word in _words(line)}
    inherited = {part.strip() for line in removed for part in SENTENCE_BREAK.split(line)}
    spans = []
    for index, line in enumerate(added):
        kept, used, first = _kept("", line), set(), True
        while True:
            pieces = []
            for piece in kept:
                near = None
                if first or len(piece.split()) > 1:
                    near = _partner(piece, bags, index, used)
                if near is None:
                    pieces.append(piece)
                else:
                    used.add(near)
                    pieces += _kept(removed[near], piece)
            if pieces == kept:
                break
            kept, first = pieces, False
        for piece in kept:
            sentences = SENTENCE_BREAK.split(piece)
            for old, parts in groupby(sentences, key=lambda part: part.strip() in inherited):
                if not old:
                    span = "".join(parts).strip()
                    if not set(_words(span)) <= known:
                        spans.append(span)
    return "\n".join(spans) or None
