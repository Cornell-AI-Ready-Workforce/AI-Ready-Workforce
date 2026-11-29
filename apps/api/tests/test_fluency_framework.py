"""AI-fluency framework: six dimensions and candidate-safe copy.

The framework module is the single source of truth for the debrief's six
sections (Dakan & Feller 4D — Delegation, Description, Discernment,
Diligence — plus Adaptive Flexibility and Present).
"""

import re

from app.services.fluency_framework import FLUENCY_DIMENSIONS

# Dataset ground truth that must never reach candidate-facing copy.
_GROUND_TRUTH_TOKENS = (
    "batch c",
    "jis",
    "germany",
    "tasten",
    "sticky",
    "1328",
    "1240",
    "88 duplicate",
    "keypilot",
)

# Internal instrumentation vocabulary candidates must never see.
_INTERNAL_TOKENS = ("manifest", "planted", "confidence", "rubric", "trigger")

_SNAKE_CASE = re.compile(r"\b[a-z0-9]+(?:_[a-z0-9]+)+\b")


def _all_candidate_copy() -> list[str]:
    texts: list[str] = []
    for dim in FLUENCY_DIMENSIONS:
        texts.append(dim.label)
        texts.append(dim.definition)
        texts.append(dim.subtitle)
    return texts


def test_definitions_exist_and_are_candidate_safe():
    definitions = {dim.key: dim.definition for dim in FLUENCY_DIMENSIONS}
    assert definitions["discernment"] == (
        "Critically evaluating AI output against the actual evidence before it ships."
    )
    for dim in FLUENCY_DIMENSIONS:
        assert dim.definition.strip(), dim.key
    for text in _all_candidate_copy():
        lowered = text.lower()
        assert not _SNAKE_CASE.search(lowered), text
        for token in _GROUND_TRUTH_TOKENS:
            assert token not in lowered, f"{token!r} leaked in {text!r}"
        for token in _INTERNAL_TOKENS:
            assert token not in lowered, f"{token!r} leaked in {text!r}"
