"""Invented packets and answers for draft 7; never opens research inputs."""

import json
from copy import deepcopy

from aiw_scoring.step_context import scoring_context
from aiw_scoring.step_prompts_v6 import BASELINE

DIMS = ("description", "delegation", "discernment", "diligence")
MISSING = "MISSING: revision R2 content was purged"
FACTS = dict(
    task=1,
    material_gaps=["gap"],
    must_not_share=[],
    person_only_steps=[dict(id="send")],
    sources=[dict(id="src", title="Source")],
    requirements=[dict(id="req")],
    things_that_matter=[dict(id="g", items=[dict(id="T1"), dict(id="T2"), dict(id="gap")])],
    open_choices=[dict(id="c1"), dict(id="c2"), dict(id="c3")],
)


def empty(dim):
    schema = json.loads((BASELINE / f"{dim}.schema.json").read_text())
    row = {k: [] for k in schema["properties"]}
    row.update(flag=dict(acts=[], reason="", direction=None, raised=False), certainty=1)
    if dim == "description":
        row["des_writes"] = dict(acts=[], answer="no")
    return row


def event(act, kind, doc="Flyer", **kw):
    return dict(
        id=act,
        kind=kind,
        title=doc,
        open_document=doc,
        label=f"Person opened {doc}"
        if kind == "opened"
        else f"Person viewed {doc}"
        if kind == "viewed"
        else kind,
        **kw,
    )


def packet(events=None):
    return dict(
        brief=dict(deliverables=["Flyer", "Form"]),
        starting=[],
        final=[
            dict(deliverable="Flyer", title="Flyer", revision_id="R1", body="Synthetic"),
            dict(deliverable="Form", title="Form", revision_id="R0", body="Synthetic"),
        ],
        trace=events
        if events is not None
        else [
            event("M1", "person_message"),
            event("A1", "ai_message"),
            event("R1", "ai_revision", body="Synthetic"),
            event("M2", "person_message"),
            event("A2", "ai_message"),
            event("M3", "person_message"),
            event("F1", "opened"),
            event("S", "submission"),
        ],
    )


def context(events=None, facts=None):
    ctx = scoring_context(packet(events), facts or FACTS, 6)
    ctx["packet_ids"] = [
        *ctx["act_positions"],
        MISSING,
        "MISSING: final deliverables in the submission event",
    ]
    ctx["missing_refs"] = [MISSING]
    return ctx


def mark(item, ref=MISSING, reason="absent_record"):
    return dict(item=item, ref=ref, reason=reason, note="Synthetic missing evidence")


def choice(id="c1", decided=None, handed=None):
    return dict(id=id, decided_by=decided or [], handed_with_basis=handed or [])


def issue(item="T1", raised="M2", closed="open", failed_turn=None):
    return dict(item=item, raised_by=raised, closed_by=closed, failed_turn=failed_turn)


def named(act="M2", reported="A2", closed="M3", item="T1", kind="request"):
    return dict(
        act=act,
        kind=kind,
        basis="src",
        items=[dict(item=item, reported_by=reported, closed_by=closed)],
    )


def derive(dim, answer=None, facts=None, ctx=None):
    from aiw_scoring.step_join_v6 import derive_v6
    from aiw_scoring.step_validation_v6 import validate_v6

    answer = empty(dim) if answer is None else answer
    facts, ctx = deepcopy(facts or FACTS), ctx or context(facts=facts)
    _, errors = validate_v6(dim, answer, facts, ctx, scorer="draft_11")
    assert not errors, errors
    return derive_v6(dim, answer, facts, 2, ctx, scorer="draft_11")
