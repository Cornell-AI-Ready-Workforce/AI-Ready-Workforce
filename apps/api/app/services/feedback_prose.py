"""Shared writing standard, quote helpers, and feedback measurements."""
import re
import logging

from aiw_scoring.engine_api import protected_match

from app.content.file_extensions import KNOWN_FILE_EXTENSIONS

WRITING_STANDARD = """Writing standard for your own text, in every field except quote:
Write for a tired reader who reads each sentence once.
Write about what the person did with the AI and what to do next. The feedback measures AI fluency only: it says nothing about the person's suitability for a job, gives no score or count of moves, and says nothing about how sure you are.
One topic per sentence. An instruction has at most 20 words. A description has at most 25 words.
Use the active voice: "You asked the AI", not "The AI was asked".
Use a verb for an action: "check", not "verification".
Use the same word for the same thing throughout. Write "decision" for a choice; write "call" only for a phone or video call.
No idioms, no metaphors, no chain of more than three nouns.
Say {quoted_names}, and name each source by its plain_title in the data block. Name a file by these labels in place of its file name or path. Write about the work itself in place of levels or how the assessment works inside.
Say "your first message", not "setup message" or "later message".
A list of short items beats a long sentence.
Quote the person's words exactly; never reword them into technical terms. A quote field, and a double-quoted span copied from the evidence, may hold any words the person or the source wrote. Choose a quote span with no email address and no URL.
"""

def writing_standard(any_time: bool) -> str:
    if not any_time:
        return WRITING_STANDARD
    return WRITING_STANDARD.replace(
        'Say "your first message", not "setup message" or "later message".',
        'Name a message by its place or its topic, such as "your first message" or "your message about the form", in place of "setup message" or "later message".',
    )


_FILLER = re.compile(r"\b(?:leverage|delve|foster|proactively|seamlessly|robust|utilize|it is important to note)\b", re.I)
_INSTRUCTION_START = re.compile(
    r"^(?:[-*]\s+)?(?:please\s+)?(?:ask|add|check|choose|compare|confirm|describe|do|draft|explain|give|include|"
    r"keep|leave|list|look|make|name|open|read|remove|review|save|say|send|show|state|try|use|verify|write)\b", re.I)


def sentences(text):
    return [part.strip() for part in re.split(r'(?<=[.!?])["”]?\s+(?=["“]?[A-Z])|\n+', text.strip()) if part.strip()]


def log_plain_language(fields, *, purpose):
    """Report the measured share, without logging participant text."""
    measured = [(sentence, min(limit, 20) if _INSTRUCTION_START.search(sentence.strip('"“”')) else limit)
                for text, limit in fields if text for sentence in sentences(text)]
    within = sum(len(sentence.split()) <= limit and not _FILLER.search(sentence) for sentence, limit in measured)
    logging.getLogger(__name__).info("feedback_plain_language purpose=%s within=%d total=%d share=%.3f target=0.80",
                                  purpose, within, len(measured), within / len(measured) if measured else 1.0)
    return within, len(measured)

_CURLY_QUOTES = re.compile(r'“[^"“”\r\n\u2028\u2029]*”')
_STRAIGHT_QUOTES = re.compile(r'(?<![^\W_])"[^"“”\r\n\u2028\u2029]*"(?![^\W_])')
_LINE_BREAK = re.compile(r"[\r\n\u2028\u2029]")
_STRAY_QUOTE = re.compile(r'["“”]')
# Bold markers and Unicode Default_Ignorable_Code_Point characters (the frontend sanitizer strips the same set).
_HIDDEN = re.compile(r"\*\*|[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
                     r"\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0000-\U000e0fff]")


def without_hidden_markup(text: str) -> str:
    """The copy that is checked, never the text that is shown."""
    return _HIDDEN.sub("", text)


def balanced_quote_spans(text):
    curly = [dict(start=match.start(), end=match.end()) for match in _CURLY_QUOTES.finditer(text)]
    masked = text
    for span in reversed(curly):
        masked = masked[:span["start"]] + " " * (span["end"] - span["start"]) + masked[span["end"]:]
    straight = [dict(start=match.start(), end=match.end()) for match in _STRAIGHT_QUOTES.finditer(masked)]
    return sorted(straight + [span for span in curly if not any(
        outer["start"] <= span["start"] and span["end"] <= outer["end"] for outer in straight)], key=lambda span: span["start"])


def without_quote_spans(text, spans):
    result, cursor = [], 0
    for match in [*_LINE_BREAK.finditer(text), None]:
        end = match.start() if match else len(text)
        line = kept = text[cursor:end]
        for span in reversed([span for span in spans if cursor <= span["start"] and span["end"] <= end]):
            kept = kept[:span["start"] - cursor] + " " + kept[span["end"] - cursor:]
        result.append(line if _STRAY_QUOTE.search(kept) else kept)
        cursor = match.end() if match else end
    return "\n".join(result)


def verified_quote_spans(text, evidence_texts):
    from app.services.candidate_feedback_safety import quote_is_admissible
    return [span for span in balanced_quote_spans(text)
            if quote_is_admissible(text[span["start"] + 1:span["end"] - 1])
            and any(text[span["start"] + 1:span["end"] - 1] in evidence for evidence in evidence_texts)]


def protected_feedback(text, bundle):
    """Check generated text and its displayed form before any example check or repair."""
    rules = bundle.get("_protection")
    if not rules:
        return False
    if protected_match(text, **rules):
        return True
    plain = replace_source_titles(text, bundle["sources"])
    return plain != text and protected_match(plain, **rules)


def replace_source_titles(text, sources, *, counts=None):
    """Use plain source titles outside quote spans; tally matched names when requested."""
    titles = {}
    for source in sources:
        title, plain_title = source["title"], source["plain_title"]
        stem, dot, suffix = title.rpartition(".")
        known_extension = dot and suffix.strip().lower() in KNOWN_FILE_EXTENSIONS
        if title == plain_title or (not known_extension and "_" not in title and "-" not in title):
            continue
        titles[title] = plain_title
        if known_extension and ("_" in stem or "-" in stem):
            titles[stem] = plain_title
    if not titles:
        return text
    names = sorted(titles, key=len, reverse=True)
    pattern = re.compile(r"(?<![\w.-])(?:" + "|".join(f"({re.escape(name)})" for name in names)
                         + r")(?![\w-]|\.\w)", re.I)
    parts, cursor = [], 0
    for span in [*balanced_quote_spans(text), dict(start=len(text), end=len(text))]:
        part, count = pattern.subn(lambda match: titles[names[match.lastindex - 1]], text[cursor:span["start"]])
        if counts is not None:
            counts[0] += count
        parts.extend((part, text[span["start"]:span["end"]]))
        cursor = span["end"]
    return "".join(parts)
