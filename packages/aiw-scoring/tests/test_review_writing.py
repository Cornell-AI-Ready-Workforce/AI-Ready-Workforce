"""Presentation changes after scoring, with writer and reviewer replies supplied locally."""

import json
from copy import deepcopy
from dataclasses import asdict, replace

import pytest
from cards_b_fixture import build_world, evidence_block, good_answer, keep_review
from test_cards_review import ADVICE, report

from aiw_scoring.cards_b_prompts import CardsError


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    return build_world(tmp_path_factory.mktemp("writing"))


def test_keep_a_request_and_replace_only_its_unproven_effect(world):
    before = deepcopy(world[1].cells)
    benefit = "This could help the AI choose details for the offsite plan."

    def writer(data):
        reply = good_answer(data)
        reply["card"]["did_well"][0].update(
            line="You asked for an offsite plan.",
            quote="for the offsite",
            why="The AI verified that the venue could host the offsite.",
        )
        return reply

    def review(data):
        reply = keep_review(data)
        reply["praise"][0]["replacement_why"] = benefit
        return reply

    result, stub = report(world, review, writers={"description": [writer]})
    card = result.cards["description"]
    original = evidence_block(stub.reviews[0])["cards"][0]
    assert asdict(card.did_well[0]) == dict(original["did_well"][0], why=benefit)
    assert asdict(card.did_well[1]) == original["did_well"][1]
    assert card.rewritten and len(stub.reviews) == 1
    assert world[1].cells == before


@pytest.mark.parametrize("tip", ["keep", "omit", "replace", "none", "disclosure"])
def test_recheck_changed_praise_even_without_a_tip_replacement(world, tip):
    spec, session = world
    steps = [dict(step_id="dil_2", tier="easy", answer="yes", acts=["M1"])]
    if tip != "none":
        warning = tip == "disclosure"
        steps.append(
            dict(
                step_id="dil_10" if warning else "dil_1",
                tier=None if warning else "medium",
                answer="no",
                acts=["M2"] if warning else [],
            )
        )
    cell = dict(session.cells["diligence"], card_steps=steps)

    def review(data):
        reply = keep_review(data)
        reply["praise"][0]["replacement_why"] = "This could earn level 3."
        if tip == "replace":
            reply["tips"][0].update(verdict="replace", replacement=ADVICE)
        if tip == "omit":
            reply["tips"][0].update(verdict="omit")
        return reply

    with pytest.raises(CardsError, match="^cards_check_failed:review:replacement$"):
        report((spec, replace(session, cells={"diligence": cell})), review)


def test_observed_reply_and_submitted_text_can_support_distinct_outcomes(world):
    def review(data):
        reply = keep_review(data)
        for row, record, span in zip(
            reply["praise"][:2], ["A3", "plan"], ["I added the venues.", "1. Hall"], strict=True
        ):
            row.update(verdict="observed", observation=dict(record_id=record, exact_span=span))
        return reply

    def writer(data):
        reply = good_answer(data)
        first, second = reply["card"]["did_well"]
        first.update(why="The AI said it added the venues.")
        second.update(why="The plan lists the hall.")
        return reply

    result, _ = report(world, review, writers={"description": [writer]})
    assert [x.why for x in result.cards["description"].did_well] == [
        "The AI said it added the venues.",
        "The plan lists the hall.",
    ]
    assert "exact_span" not in json.dumps(asdict(result))


@pytest.mark.parametrize(
    ("record", "span"),
    [
        ("M2", "The hall."),
        ("plan", "1. Venue"),
        ("plan", "  "),
        ("A3", "Added the venues."),
        ("R2", "Venue"),
        ("R2", "1. Hall\nNote"),
        ("missing", "Hall"),
    ],
)
def test_observation_needs_a_matching_reply_or_current_file(world, record, span):
    def review(data):
        reply = keep_review(data)
        reply["praise"][0].update(
            verdict="observed", observation=dict(record_id=record, exact_span=span)
        )
        return reply

    with pytest.raises(CardsError, match="^cards_check_failed:review:evidence$"):
        report(world, review)


def test_a_reply_cannot_show_the_effect_of_a_later_action(world):
    def review(data):
        reply = keep_review(data)
        edit = next(row for row in reply["praise"] if row["step_id"] == "dil_8")
        edit.update(verdict="observed", observation=dict(record_id="A3", exact_span="venues"))
        return reply

    with pytest.raises(CardsError, match="^cards_check_failed:review:evidence$"):
        report(world, review)


@pytest.mark.parametrize(
    ("record", "span"),
    [("A1", "Which venue?"), ("A2", "Added the venues."), ("R2", "1. Hall")],
)
def test_later_ai_evidence_keeps_a_separate_disclosure(world, record, span):
    spec, session = world
    warning = dict(step_id="dil_10", tier=None, answer="no", acts=["M2"])
    cells = dict(
        description=session.cells["description"],
        diligence=dict(session.cells["diligence"], card_steps=[warning]),
    )

    def review(data):
        reply = keep_review(data)
        reply["praise"][0].update(
            verdict="observed", observation=dict(record_id=record, exact_span=span)
        )
        return reply

    result, stub = report((spec, replace(session, cells=cells)), review)
    acts = evidence_block(stub.reviews[0])["acts"]
    assert next(a["added"] for a in acts if a["id"] == "R2") == ["1. Hall", "Note"]
    assert result.cards["description"].did_well[0].act_id == "M1"
    assert result.cards["diligence"].next_step.step_id == "dil_10"
    assert result.top_tip == "diligence"


def test_earlier_question_cannot_show_an_effect_of_the_answer(world):
    def review(data):
        reply = keep_review(data)
        answer = next(row for row in reply["praise"] if row["step_id"] == "del_6")
        answer.update(
            verdict="observed", observation=dict(record_id="A1", exact_span="Which venue?")
        )
        return reply

    with pytest.raises(CardsError, match="^cards_check_failed:review:evidence$"):
        report(world, review)


def test_revision_without_a_parent_cannot_prove_an_addition(world):
    spec, session = world
    packet = session.packet.text
    start = packet.index("@@ -1,3 +1,4 @@")
    fence = packet.rindex("```diff", 0, start)
    text = (
        packet[:fence]
        + "MISSING: parent r1 content; diff from empty\n\n"
        + "```diff\n@@ -0,0 +1,3 @@\n+# Plan\n+1. Hall\n+2. Budget\n"
        + packet[packet.index("```", start) :]
    )

    def review(data):
        revision = next(a for a in data["acts"] if a["id"] == "R2")
        assert revision["added"] == [] and "1. Hall" in revision["text"]
        reply = keep_review(data)
        reply["praise"][0].update(
            verdict="observed", observation=dict(record_id="R2", exact_span="1. Hall")
        )
        return reply

    with pytest.raises(CardsError, match="^cards_check_failed:review:evidence$"):
        report((spec, replace(session, packet=session.packet._replace(text=text))), review)


@pytest.mark.parametrize(
    "verdict,reason",
    [
        ("action", "This could ."),
        ("action", "The AI verified that the venue could host the offsite."),
        ("observed", "The AI verified that the venue could host the offsite."),
        ("observed", "This could help the AI pick a venue."),
    ],
)
def test_a_repair_needs_a_benefit_and_an_action_verdict(world, verdict, reason):
    def review(data):
        reply = keep_review(data)
        reply["praise"][0].update(
            verdict=verdict,
            observation=dict(record_id="plan", exact_span="# Plan")
            if verdict == "observed"
            else None,
            replacement_why=reason,
        )
        return reply

    with pytest.raises(CardsError, match="^cards_check_failed:review:replacement$"):
        report(world, review)


@pytest.mark.parametrize(
    ("dim", "target", "needs", "rejects"),
    [
        (
            "delegation",
            "del_11",
            "new_section_or_deliverable_uses_ai_draft",
            "editing_existing_text_counts",
        ),
        ("discernment", "dis_2", "person_judges_a_feature_of_ai_output", "a_request_alone_counts"),
    ],
)
@pytest.mark.parametrize("any_time", [False, True])
def test_writer_and_review_get_the_same_action_boundaries(
    world, dim, target, needs, rejects, any_time
):
    spec, session = world
    if any_time:
        from test_library_s4 import s4_unit

        spec = s4_unit(False).rubric
    cell = dict(
        session.cells[dim], card_steps=[dict(step_id=target, answer="no", tier="medium", acts=[])]
    )
    saved = deepcopy(cell)
    result, stub = report((spec, replace(session, cells={dim: cell})), keep_review)
    assert result.cards[dim].next_step.step_id == target
    (writer,) = stub.bodies
    (review,) = stub.reviews
    (row,) = evidence_block(writer)["steps"]
    assert row["credit_conditions"][needs] is True
    assert row["credit_conditions"][rejects] is False
    if target == "del_11":
        assert row["credit_conditions"]["whole_draft_as_basis_counts"] is any_time
    assert evidence_block(review)["cards"][0]["steps"] == [row]
    assert cell == saved
