"""Card writer B package data (draft 13, L503) and its pure text helpers.

The five card text files hold the 3 Nov draft 13 writer B constants of the lab build
(cards-chat-prompts.py: B_RULES, B_DEFS, B_EXAMPLES, B_OUTPUT, B_REQUEST), with the S10
owner picks in rules, definitions and output. Each file ends with one newline that the
loader drops. card_schema.json, rewrite_fixes.json and
step_questions.json are package text for the B output shape. The review rules,
request and schema are bound to the same feedback checkpoint. render_labels and
render_prompt are copied from the lab demo (cards_demo_inputs.py) on purpose: the package
does not import the lab. WRITING_STANDARD and CARD_REWRITE_REQUEST stay in apps/api; the
caller passes them in, so each text keeps one source.
"""

import json
import re
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from importlib.resources import files

import fastjsonschema

CHECKS = (
    "steps",
    "selection",
    "act",
    "quote_field",
    "inline_quote",
    "protected_value",
    "fact_ref",
    "empty",
    "rating_words",
    "unfinished",
    "invalid_json_or_shape",
)
# The label keys every label set holds (L547): the main deliverable and the request source.
# Each other deliverable role adds "<role>_label".
LABELS = ("primary_label", "primary_source_label")
TEXT_FILES = dict(
    rules="card_rules.txt",
    definitions="card_definitions.txt",
    examples="card_examples.txt",
    output="card_output_description.txt",
    request="card_request.txt",
    review_rules="review_rules.txt",
    review_request="review_request.txt",
)


class CardsError(ValueError):
    """A fixed failure code. It names dimensions, checks and call failures, never input text."""


@dataclass(frozen=True)
class CardPrompts:
    rules: str
    definitions: str
    examples: str
    output: str
    request: str
    review_rules: str
    review_request: str
    review_schema: dict
    schema: dict
    fixes: dict
    questions: dict


def _read(name: str) -> str:
    return files(__package__).joinpath("schemas", "cards_b", name).read_text(encoding="utf-8")


def load_card_prompts(*, any_time: bool) -> CardPrompts:
    """Read and check the writer B package data. Each call returns new objects."""
    texts = {key: _read(name).removesuffix("\n") for key, name in TEXT_FILES.items()}
    if any_time:
        for key in ("rules", "examples"):
            addition = _read(f"card_{key}_any_time.txt").removesuffix("\n")
            if not addition.strip():
                raise CardsError("cards_prompt_text_missing")
            texts[key] += "\n" + addition
    if any(not text.strip() for text in texts.values()):
        raise CardsError("cards_prompt_text_missing")
    fixes = json.loads(_read("rewrite_fixes.json"))
    if list(fixes) != list(CHECKS) or any(
        not isinstance(text, str) or not text.strip() for text in fixes.values()
    ):
        raise CardsError("cards_rewrite_fix_missing")
    questions = {}
    for step, row in json.loads(_read("step_questions.json")).items():
        if (
            not isinstance(row, dict)
            or set(row) != {"question", "source"}
            or not isinstance(row["question"], str)
            or not row["question"].strip()
        ):
            raise CardsError("cards_question_invalid")
        questions[step] = row["question"]
    schema = json.loads(_read("card_schema.json"))
    review_schema = json.loads(_read("review_schema.json"))
    return CardPrompts(
        **texts, schema=schema, review_schema=review_schema, fixes=fixes, questions=questions
    )


def step_questions() -> dict[str, str]:
    """The plain question of each step id, as the card writer names a card's steps (L504)."""
    return load_card_prompts(any_time=False).questions


def _join(items: list[str], word: str) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + f" {word} " + items[-1]


def label_lists(labels: Mapping[str, str]) -> dict[str, str]:
    """The list tokens over the deliverable labels, main deliverable first (L547):
    {deliverables_or}, {deliverables_and}, {quoted_names}, which quotes "the AI" and each
    deliverable, and {both_or_all}: "both" for two deliverables, "all" otherwise."""
    bad = next((key for key in labels if re.fullmatch(r"[a-z][a-z0-9_]*_label", key) is None), None)
    if bad is not None:
        raise CardsError(f"cards_feedback_labels_invalid:{bad}")
    names = [labels["primary_label"]]
    names += [value for key, value in labels.items() if key not in LABELS]
    return dict(
        deliverables_or=_join([f"your {name}" for name in names], "or"),
        deliverables_and=_join(names, "and"),
        quoted_names=_join(['"the AI"', *(f'"your {name}"' for name in names)], "and"),
        both_or_all="both" if len(names) == 2 else "all",
    )


def render_labels(text: str, labels) -> str:
    """Put the scenario's feedback labels in their {label} slots and the list tokens (demo rule,
    LIVE checks)."""
    if not isinstance(labels, Mapping) or any(key not in labels for key in LABELS):
        raise CardsError("cards_feedback_labels_invalid")
    for key in labels:
        value = labels.get(key)
        if (
            not isinstance(value, str)
            or not value.strip()
            or value[0].isupper()
            or "{" in value
            or "}" in value
        ):
            raise CardsError(f"cards_feedback_label_invalid:{key}")
        text = text.replace("{" + key + "}", value)
    for key, value in label_lists(labels).items():
        text = text.replace("{" + key + "}", value)
    return text


def render_prompt(rules: str, data, task: str) -> str:
    return (
        rules
        + "\n## Evidence\n"
        + json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)
        + "\n## Task\n"
        + task
    )


def make_prompt(data, prompts, writing_standard: str) -> dict:
    """System text, user text, the step-specialized schema and its validator."""
    labels = data["feedback_labels"]
    system = render_labels(
        "\n".join(
            (
                "## Rules",
                prompts.rules,
                writing_standard,
                "## Definitions",
                prompts.definitions,
                "## Examples",
                prompts.examples,
                "## Output",
                prompts.output,
            )
        ),
        labels,
    )
    schema = deepcopy(prompts.schema)
    step_ids = [step["step_id"] for step in data["steps"]]

    def replace(node):
        if isinstance(node, list):
            for item in node:
                replace(item)
        elif isinstance(node, dict):
            if isinstance(node.get("description"), str):
                node["description"] = render_labels(node["description"], labels)
            if "step_id" in node.get("properties", {}):
                node["properties"]["step_id"]["enum"] = list(step_ids)
            for item in node.values():
                replace(item)

    replace(schema)
    return dict(
        system=system,
        user=render_prompt("", data, prompts.request),
        schema=schema,
        validate=fastjsonschema.compile(deepcopy(schema), use_default=False),
    )
