"""The wording of each step: the engine wording merged with a scenario unit's wording (L537).

The frozen snapshot can replace the engine question (L504). The engine supplies its L533 phrase
(AF_PHRASES) and the L534 nested pairs (NESTED_IN). A unit wording maps each new item id to
{question, phrase, nested_in?}; nested_in names the stronger step. The caller decodes it from the session unit's
wording file, or passes None for a session without one. A unit adds ids and never replaces an engine id. The push
checks judge the text and the nesting; the merge refuses only what it cannot merge.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from aiw_scoring.engine_api import step_questions

from app.services.steps_af_phrases import AF_PHRASES, NESTED_IN

UNIT_KEYS = frozenset({"question", "phrase", "nested_in"})


@dataclass(frozen=True)
class StepsWording:
    questions: dict[str, str]
    phrases: dict[str, str]
    nested_in: dict[str, str]


def steps_wording(
    unit: Mapping[str, Any] | None, *, library_questions: Mapping[str, str],
    library_phrases: Mapping[str, str] | None = None,
) -> StepsWording:
    """The engine wording, with the unit wording added when there is one. None adds no scenario steps.

    Error codes (ValueError): steps_wording_invalid, steps_wording_invalid:<id>,
    steps_wording_engine_override:<id>.
    """
    questions, phrases, nested_in = step_questions(), dict(AF_PHRASES), dict(NESTED_IN)
    questions.update(library_questions)
    phrases.update(library_phrases or {})
    if unit is None:
        return StepsWording(questions, phrases, nested_in)
    if not isinstance(unit, Mapping):
        raise ValueError("steps_wording_invalid")
    engine = questions.keys() | phrases.keys() | nested_in.keys()
    for step, row in unit.items():
        if step in engine:
            raise ValueError(f"steps_wording_engine_override:{step}")
        if (not isinstance(step, str) or not isinstance(row, Mapping)
                or not {"question", "phrase"} <= row.keys() <= UNIT_KEYS
                or not all(isinstance(text, str) and text.strip() for text in row.values())
                or row.get("nested_in") == step):
            raise ValueError(f"steps_wording_invalid:{step}")
        questions[step], phrases[step] = row["question"], row["phrase"]
        if "nested_in" in row:
            nested_in[step] = row["nested_in"]
    return StepsWording(questions, phrases, nested_in)
