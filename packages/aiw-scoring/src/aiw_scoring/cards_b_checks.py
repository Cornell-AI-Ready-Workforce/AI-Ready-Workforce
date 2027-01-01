"""The writer B checks as runtime validation of one card answer.

fact_texts, answer_json and the check loop are copied from the lab demo (cards_demo.py) on
purpose, so the package does not import the lab, and adapted to the B output shape:
card.did_well, card.next_step and review_conflicts. Each failure is {"field": path,
"error": check}; neither field holds answer or participant text.
"""

import json
import logging
import re

from aiw_scoring.cards_b_data import is_person
from aiw_scoring.cards_b_prompts import CHECKS

# Rating forms, in any case: "level" or "levels" as a word (level 5, level five, levels 3-4),
# a level joined to a number (level-5, 5-level, five-level), a step id (DES_10, dil-9, dis2)
# and a score out of 5 (4/5, not a date such as 3/5/2026). A compound such as high-level
# passes, as in the lab regex.
NUMBER = r"(?:\d+|zero|one|two|three|four|five|six|seven|eight|nine|ten)"
RATING = re.compile(
    r"(?<![\w-])levels?(?![\w-])"
    rf"|\blevels?-{NUMBER}\b|\b{NUMBER}-levels?\b"
    r"|\b(?:des|del|dis|dil)[_-]?\d+\b"
    r"|(?<![\w/])[1-5]/5(?![\w/])",
    re.IGNORECASE,
)
# What a rating-only quote holds besides rating words: numbers, I-V, "of" and "out of"
# ("level five", "Level 4 out of 5", "Level V").
RATING_FILL = re.compile(rf"\b(?:{NUMBER}|i|ii|iii|iv|v|of|out\s+of)\b", re.IGNORECASE)
# Copies of apps/api candidate_feedback_safety._EMAIL_RE and _URL_RE and of feedback_prose
# _HIDDEN (bold markers and Default_Ignorable_Code_Point characters). The package does not
# import apps/api, so the LIVE rule is duplicated here on purpose; keep them in step.
EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
HIDDEN = re.compile(
    r"\*\*|[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e"
    r"\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8\U0001bca0-\U0001bca3"
    r"\U0001d173-\U0001d17a\U000e0000-\U000e0fff]"
)
# Quotation forms the check does not read: guillemets, low-9 and reversed marks, CJK
# brackets and full-width marks. A field with one of them fails inline_quote.
UNREAD_MARKS = re.compile(
    "[\u00ab\u00bb\u2039\u203a\u201a\u201b\u201e\u201f\u300c-\u300f\u301d-\u301f\uff02\uff07]"
)
DOUBLE_MARKS = re.compile('["\u201c\u201d]')
# A single-quoted span: an opening ' or \u2018 after a non-word character, up to the first
# closing ' or \u2019 before a non-word character. An apostrophe inside a word, one before
# s at a word end ((Hall)'s), or one before a 2-digit year after Q1-Q4, H1, H2 or FY
# (Q3 '26), opens nothing; '12 seats' is a quote.
SINGLE_SPAN = re.compile(
    "(?<!\\w)['\u2018](?!s\\b|(?<=(?:Q[1-4]|H[12]|FY) ')\\d\\d\\b)"
    "(?=\\S)(.+?)(?<=\\S)['\u2019](?!\\w)",
    re.DOTALL,
)
# A mark left outside every span that is not an apostrophe: an unclosed, empty or blank
# quote, a padded span, a lone ', '' (as in ``x''), or a \u2019 after a space. An apostrophe
# follows a word character, or comes before s at a word end (U.S.'s) or before a 2-digit
# year after Q1-Q4, H1, H2 or FY (Q3 '26, Q3 \u201926); \u201912 seats\u2019 is stray.
STRAY_MARK = re.compile("\u2018|(?<!\\w)['\u2019](?!s\\b|(?<=(?:Q[1-4]|H[12]|FY) ['\u2019])\\d\\d)")
# quote field: at least 3 characters after strip, unless the quote is a whole line of the
# person text. An edit that adds only "$3" has no longer span to copy.
MIN_QUOTE = 3
LETTER = re.compile(r"[^\W\d_]")
# A finished field ends in . ! or ?, then any closing quotation marks and brackets
# (...the summary." or ...the summary.)) and white space (issue #556).
FINISHED = re.compile("[.!?][\"'\u2019\u201d)\\]]*\\s*\\Z")


def fact_texts(data, changes) -> dict[str, list[str]]:
    """Every text a review_conflicts span may cite, by its id."""
    texts = {
        act["id"]: [act[k] for k in ("text", "added", "removed") if act[k] is not None]
        for act in data["acts"]
    }
    for key, parts in changes.items():
        texts[key] = parts["added"] + parts["removed"]
    texts.update({row["source_id"]: [row["text"]] for row in data["sources"]})
    texts.update({row["slot_id"]: [row["text"]] for row in data["final_files"]})
    facts = data["facts"]
    texts.update(
        {
            row["id"]: [
                text
                for text in (
                    row["name"],
                    row["principal_part"],
                    *(row["options_named_by_brief"] or []),
                )
                if text is not None
            ]
            for row in facts["open_choices"]
        }
    )
    texts.update(
        {
            item["id"]: [item["condition"]]
            for group in facts["things_that_matter"]
            for item in group["items"]
        }
    )
    texts.update({row["id"]: [row["text"]] for row in facts["requirements"]})
    lists = ("open_choices", "things_that_matter", "requirements")
    texts.update({key: [value] for key, value in facts.items() if key not in lists})
    return texts


def _strings(node, key=None):
    """Every string in the facts block except ids."""
    if isinstance(node, str):
        return [] if key == "id" else [node]
    if isinstance(node, dict):
        return [text for name, value in node.items() for text in _strings(value, name)]
    if isinstance(node, list):
        return [text for value in node for text in _strings(value, key)]
    return []


def quote_spans(text) -> list[tuple[int, int]] | None:
    """Where the quoted spans of one field start and end, or None for a form the check does
    not read.

    Double marks (" \u201c \u201d) pair in order, across lines and next to letters; a pair
    that opens with \u201d or closes with \u201c, or an odd count, is unread. Single-quoted
    spans are read with each double-quoted span masked; a stray mark left over is unread.
    """
    if UNREAD_MARKS.search(text):
        return None
    marks = list(DOUBLE_MARKS.finditer(text))
    if len(marks) % 2:
        return None
    spans, masked = [], text
    for opening, closing in zip(marks[::2], marks[1::2], strict=True):
        if opening[0] == "\u201d" or closing[0] == "\u201c":
            return None
        spans.append((opening.end(), closing.start()))
        # The mask is word characters, so a mark right after it ("Venue"'s) is an apostrophe.
        size = closing.end() - opening.start()
        masked = masked[: opening.start()] + "_" * size + masked[closing.end() :]
    spans += [match.span(1) for match in SINGLE_SPAN.finditer(masked)]
    if STRAY_MARK.search(SINGLE_SPAN.sub(" ", masked)):
        return None
    return spans


def outside(text, spans) -> str:
    """The text with the given spans cut out; their quotation marks stay. Spans may nest."""
    pieces, cursor = [], 0
    for start, end in sorted(spans):
        pieces.append(text[cursor:start])
        cursor = max(cursor, end)
    return "".join([*pieces, text[cursor:]])


def long_enough(quote, person_text) -> bool:
    """A quote holds MIN_QUOTE characters or is one whole, non-blank line of the person text."""
    span = quote.strip()
    whole_lines = {line.strip() for line in (person_text or "").splitlines()}
    return len(span) >= MIN_QUOTE or bool(span) and span in whole_lines


def admissible_quote(span) -> bool:
    """A quote is admissible with no email address and no URL once hidden marks go."""
    checked = HIDDEN.sub("", span)
    return not (EMAIL.search(checked) or URL.search(checked))


def answer_json(raw):
    answer = json.loads(raw)
    json.dumps(answer, allow_nan=False)
    return answer


def validate_answer(raw, data, validate, changes=None, *, protected=None):
    """Return the parsed answer (None when it is not schema-valid JSON) and the failures."""
    try:
        answer = answer_json(raw)
        validate(answer)
    except ValueError:
        return None, [{"field": "response", "error": "invalid_json_or_shape"}]
    failures = []

    def fail(field, check):
        entry = {"field": field, "error": check}
        if entry not in failures:
            failures.append(entry)

    acts = {act["id"]: act for act in data["acts"]}
    people = {act["id"] for act in data["acts"] if is_person(act)}
    steps = {step["step_id"]: step for step in data["steps"]}
    changes = changes or {}
    texts = fact_texts(data, changes)
    pool = [text for parts in texts.values() for text in parts] + _strings(data["facts"])

    def text_field(path, value):
        if value is None:
            return
        if not value.strip():
            fail(path, "empty")
        elif not FINISHED.search(value):
            fail(path, "unfinished")
        spans = quote_spans(value)
        verified = [
            (start, end)
            for start, end in spans or []
            if (span := value[start:end]).strip()
            and admissible_quote(span)
            and any(span in text for text in pool)
        ]
        # A verified quote may hold rating words ("Level 2 support"); the card's own words
        # may not, nor a quote that is only a rating ("level", "4/5", "level five").
        worded = [
            (start, end)
            for start, end in verified
            if LETTER.search(RATING_FILL.sub("", RATING.sub("", value[start:end])))
        ]
        if RATING.search(outside(value, worded)):
            fail(path, "rating_words")
        if spans is None or len(verified) < len(spans):
            fail(path, "inline_quote")

    def person_quote(act, quote):
        if not act or not act["person_text"] or quote not in act["person_text"]:
            return False
        if act["id"] in changes:
            edit = changes[act["id"]]
            return any(quote in part for part in edit["added"]) and not any(
                quote in phrase for phrase in edit.get("retained", ())
            )
        return act["added"] is None or quote in act["added"]

    def line_checks(path, line, eligible):
        if protected:
            for key in ("line", "quote", "why", "try_message"):
                if line.get(key) and protected(line[key]):
                    fail(f"{path}.{key}", "protected_value")
        act = acts.get(line["act_id"])
        if line["act_id"] not in eligible:
            fail(path + ".act_id", "act")
        quote = line["quote"]
        if quote is not None and (
            not act
            or not long_enough(quote, act["person_text"])
            or not admissible_quote(quote)
            or not person_quote(act, quote)
        ):
            fail(path + ".quote", "quote_field")
        for key in ("line", "why", "try_message"):
            if key in line:
                text_field(f"{path}.{key}", line[key])

    card = answer["card"]
    if [line["step_id"] for line in card["did_well"]] != data["did_well_steps"]:
        fail("card.did_well", "steps")
    for index, line in enumerate(card["did_well"]):
        cited = steps[line["step_id"]]["acts"]
        line_checks(f"card.did_well[{index}]", line, set(cited) if cited else {None})
    expected, line = data["next_step"], card["next_step"]
    if (line is None) != (expected is None) or (
        line is not None and line["step_id"] != expected["step_id"]
    ):
        fail("card.next_step", "selection")
    if line is not None:
        line_checks("card.next_step", line, {None, *people})
        if line["step_id"] in ("dil_5", "dil_10"):
            if line["quote"] is not None:
                fail("card.next_step.quote", "quote_field")
            if line["try_message"] is not None:
                fail("card.next_step.try_message", "selection")
    for index, conflict in enumerate(answer["review_conflicts"]):
        path = f"review_conflicts[{index}].fact_refs"
        if not conflict["fact_refs"]:
            fail(path, "fact_ref")
        for number, ref in enumerate(conflict["fact_refs"]):
            if not ref["exact_span"].strip() or not any(
                ref["exact_span"] in text for text in texts.get(ref["source_id"], ())
            ):
                fail(f"{path}[{number}]", "fact_ref")
    return answer, failures


def check_names(failures) -> tuple[str, ...]:
    return tuple(name for name in CHECKS if any(entry["error"] == name for entry in failures))


def checked_lines(content, block, validate, changes, protected, reported_omissions):
    """Apply the same schema and evidence checks to each proposed line independently."""
    try:
        raw = answer_json(content)
    except ValueError, TypeError:
        raw = None
    card = raw.get("card") if isinstance(raw, dict) else None
    if not isinstance(card, dict):
        return None, [{"field": "response", "error": "invalid_json_or_shape"}]

    errors = []
    expected = block["did_well_steps"]
    kept = []

    def valid(lines, tip, steps, selection, conflicts, praise_index=None):
        part = dict(block, did_well_steps=steps, next_step=selection)
        item = dict(card=dict(did_well=lines, next_step=tip), review_conflicts=conflicts)
        _, failures = validate_answer(
            json.dumps(item), part, validate, changes, protected=protected
        )
        for failure in failures:
            if praise_index is not None:
                # The isolated check sees a one-line list. The rewrite sees the original.
                path = f"card.did_well[{praise_index}]"
                field = failure["field"]
                failure["field"] = path if field == "response" else field.replace(
                    "card.did_well[0]", path, 1
                )
            errors.append(failure)
        return not failures

    entries = card.get("did_well")
    if not isinstance(entries, list):
        errors.append(dict(field="card.did_well", error="invalid_json_or_shape"))
        entries = []
    remaining = expected
    supplied = set()
    for index, line in enumerate(entries):
        step = line.get("step_id") if isinstance(line, dict) else None
        if isinstance(step, str):
            supplied.add(step)
        if step not in remaining:
            errors.append(dict(field=f"card.did_well[{index}]", error="steps"))
        elif valid([line], None, [step], None, [], praise_index=index):
            kept.append(line)
            remaining = remaining[remaining.index(step) + 1 :]
    for step in expected:
        if step not in supplied and step not in reported_omissions:
            reported_omissions.add(step)
            logging.getLogger(__name__).warning(
                "writer_omission dimension=%s step_id=%s", block["dimension"], step
            )
    tip = card.get("next_step")
    if not valid([], tip, [], block["next_step"], []):
        tip = None
    refs = raw.get("review_conflicts")
    checked = (
        [ref for ref in refs if valid([], None, [], None, [ref])] if isinstance(refs, list) else []
    )
    for failure in errors:
        logging.getLogger(__name__).warning(
            "writer_drop dimension=%s field=%s reason=%s",
            block["dimension"],
            failure["field"],
            failure["error"],
        )
    answer = dict(card=dict(did_well=kept, next_step=tip), review_conflicts=checked)
    if not kept and tip is None:
        if errors:
            return None, errors
        # Empty praise is allowed only for a complete, well-formed answer.
        try:
            validate(raw)
        except ValueError:
            return None, [dict(field="response", error="invalid_json_or_shape")]
    return answer, errors if block["next_step"] and tip is None else []


def merge_lines(first, rewrite, expected):
    """Fill gaps by step id, preserving the rubric order across both answers."""
    if first is None or rewrite is None:
        return first or rewrite
    lines = {line["step_id"]: line for answer in (rewrite, first)
             for line in answer["card"]["did_well"]}
    return dict(
        card=dict(
            did_well=[lines[step] for step in expected if step in lines],
            next_step=first["card"]["next_step"] or rewrite["card"]["next_step"],
        ),
        review_conflicts=first["review_conflicts"] + [
            ref for ref in rewrite["review_conflicts"] if ref not in first["review_conflicts"]
        ],
    )
