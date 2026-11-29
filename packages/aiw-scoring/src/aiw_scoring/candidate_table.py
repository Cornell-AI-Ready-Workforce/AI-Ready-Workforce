"""The shared trace kinds and mandatory title map of a candidates table."""

from collections.abc import Mapping
from dataclasses import dataclass

AI_OUT = frozenset({'ai_message', 'ai_question', 'ai_change', 'ai_revision'})
WORDS = frozenset({'person_message', 'person_answer'})
EDITS = frozenset({'person_edit', 'person_restore'})
ITEM_LISTS = (
    'dis_questions_claim', 'dis_judges_part', 'dis_fixes_form', 'dis_reasoned',
    'dis_content_changes',
)
TRANSFORM_FIELDS = frozenset({*ITEM_LISTS, 'dis_issues', 'dis_unreasoned_edits'})


@dataclass(frozen=True)
class CandidateTable:
    rows: tuple[tuple[str, tuple[str, ...]], ...]
    kinds: Mapping[str, str]
    edit_titles: Mapping[str, str | None]
