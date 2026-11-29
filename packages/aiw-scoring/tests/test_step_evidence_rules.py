"""L399 shared rules and parsed kinds."""

from copy import deepcopy

import pytest
from draft6_support import packet

from aiw_scoring.rating_packet import PERSON_KINDS
from aiw_scoring.step_context import ai_failure_context
from aiw_scoring.step_evidence_rules import rejected_closers


@pytest.mark.parametrize("field,kind,act,label,permitted", [
    # Keep each admitted kind, a person non-closer, an AI act and a missing act.
    ('dis_issues', 'person_message', 'M1', 'Person message', True),
    ('dis_issues', 'person_answer', 'M2', 'Person answer to P1', True),
    ('dis_issues', 'person_edit', 'R1', 'Person edit saved', True),
    ('dis_issues', 'person_restore', 'R2', 'Person restored', True),
    ('dis_issues', 'deliverable_choice', 'D1', 'Person chose Plan', True),
    ('dis_issues', 'submission', 'S', 'Person submitted', True),
    ('dis_issues', 'opened', 'F1', 'Person opened Plan', False),
    ('dis_issues', 'ai_message', 'A1', 'AI message', False),
    ('dis_issues', 'missing', 'F999', None, False),

], ids=lambda value: str(value))
def test_closers_use_parsed_kinds_only(field, kind, act, label, permitted):
    context = ai_failure_context(packet())
    entries = [
        {"raised_by": "M1", "closed_by": "open", "item": "item"},
        {"raised_by": "M1", "closed_by": act, "item": "item"},
    ]
    before = deepcopy(entries)
    expected = [] if permitted else [dict(field=field, index=1, act=act, kind=kind)]
    assert rejected_closers(entries, field, context["act_kinds"]) == expected
    assert entries == before
    if act != "F999":
        assert context["act_kinds"][act] == kind and act in context["act_positions"]
    assert {"opened", "viewed"} <= PERSON_KINDS
