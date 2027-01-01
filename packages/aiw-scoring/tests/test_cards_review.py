"""One independent review of the actual card drafts. The responses here are scripted."""

import json
from copy import deepcopy
from dataclasses import asdict, replace

import pytest
from cards_b_fixture import (
    EVIDENCE,
    FACTS,
    CardStub,
    build_world,
    evidence_block,
    good_answer,
    keep_review,
    write,
)

from aiw_scoring.cards_b_prompts import CardsError
from aiw_scoring.engine_runner import Response

PROOF = dict(
    item_id="T1",
    source_id="source-1",
    source_quote="The hall is closed.",
    slot_id="plan",
    file_quotes=["# Plan", "1. Hall"],
)
ADVICE = dict(
    line="Check the proposed venue against the request before confirming it.",
    why="The plan names the hall, which the request says is closed.",
    try_message="Compare the planned venue with the closures in the request and flag conflicts.",
)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    return build_world(tmp_path_factory.mktemp("review"))


def report(world, review, *, writers=None, evidence=None, facts=None, **options):
    spec, session = world
    transport = CardStub({**(writers or {}), "review": [review]})
    if evidence is None:
        evidence = deepcopy(EVIDENCE)
        evidence["sources"][0]["text"] = "The hall is closed. Use an open venue."
    if facts is None:
        facts = deepcopy(FACTS)
        facts["things_that_matter"][0]["items"][0]["condition"] = "Use an open venue."
    return write(spec, session, transport, evidence=evidence, facts=facts, **options), transport


def correction(data):
    answer = keep_review(data)
    tip = next(row for row in answer["tips"] if row["step_id"] == "dil_1")
    tip.update(verdict="replace", replacement=ADVICE.copy())
    answer["priority"] = dict(
        step_id="dil_1", evidence=dict(PROOF, missing_literal=None), impact="blocks_use"
    )
    return answer


def test_review_sees_repaired_cards_once_and_redirects_an_available_check(world):
    before = deepcopy(world[1].cells)
    calls = []

    def repaired(data):
        answer = good_answer(data)
        answer["card"]["next_step"]["line"] = "Give a new example before drafting."
        return answer

    payload, stub = report(
        world,
        correction,
        writers={"description": [lambda _: "bad", repaired]},
        observe_call=lambda dim, stage, _: calls.append((dim, stage)),
    )
    assert len(stub.reviews) == 1
    assert len(stub.bodies) == 5 and calls[-1] == ("review", "review")
    request = evidence_block(stub.reviews[0])
    assert [card["dimension"] for card in request["cards"]] == list(before)
    assert request["cards"][0]["next_step"]["line"] == "Give a new example before drafting."
    assert request["final_files"][0]["text"] == "# Plan\n1. Hall\n2. Cost"
    assert request["sources"][0]["text"].startswith(PROOF["source_quote"])
    assert payload.top_tip == "diligence"
    assert asdict(payload.cards["diligence"].next_step) == dict(
        step_id="dil_1", act_id=None, quote=None, **ADVICE
    )
    assert payload.cards["diligence"].rewritten
    assert "source_quote" not in json.dumps(asdict(payload))
    assert world[1].cells == before


def test_only_the_bad_claim_is_removed_when_two_lines_cite_one_action(world):
    spec, session = world
    cell = deepcopy(session.cells["description"])
    cell["card_steps"] = [
        dict(step_id=step, answer="yes", tier="easy", acts=["M2"]) for step in ("des_1", "des_2")
    ]

    def conflicting(data):
        answer = good_answer(data)
        first, second = answer["card"]["did_well"]
        first.update(line="You named the hall.", why="It was an open venue.")
        second.update(line="You answered the venue question.", why="That could guide the draft.")
        return answer

    def review(data):
        assert len(data["cards"]) == 1
        answer = keep_review(data)
        answer["praise"][0].update(verdict="contradicted", evidence=PROOF)
        return answer

    payload, _ = report(
        (spec, replace(session, cells={"description": cell})),
        review,
        writers={"description": [conflicting]},
    )
    card = payload.cards["description"]
    assert [(line.step_id, line.act_id) for line in card.did_well] == [("des_2", "M2")]
    assert card.level == cell["level"] and payload.top_tip is None
    assert [row["answer"] for row in cell["card_steps"]] == ["yes", "yes"]


def test_keep_supported_result_drop_unsupported_claim_and_retire_unsafe_tip(world):
    def review(data):
        answer = keep_review(data)
        answer["praise"][0].update(verdict="verified", evidence=PROOF)
        answer["praise"][1].update(verdict="unsupported")
        for row in answer["tips"]:
            if row["step_id"] == "del_5":
                row.update(verdict="omit")
        return answer

    payload, _ = report(world, review)
    assert [line.step_id for line in payload.cards["description"].did_well] == ["des_2"]
    assert payload.cards["delegation"].next_step is None
    assert payload.top_tip == "description"


@pytest.mark.parametrize(
    "fault",
    [
        "stale",
        "blank",
        "source_title",
        "other_item",
        "wrong_file",
        "wrong_source",
        "other_step",
        "removed_priority",
        "incompatible",
        "bad_quote",
        "ratings",
        "missing",
        "duplicate",
    ],
)
def test_invalid_review_is_never_served_or_repaired_in_a_second_review(world, fault):
    def invalid(data):
        answer = correction(data)
        focus = answer["priority"]
        tip = next(row for row in answer["tips"] if row["step_id"] == "dil_1")
        if fault == "stale":
            focus["evidence"]["file_quotes"] = ["# Plan", "1. Venue"]
        elif fault == "blank":
            focus["evidence"]["source_quote"] = " "
        elif fault == "source_title":
            focus["evidence"]["source_quote"] = "request"
        elif fault == "other_item":
            focus["evidence"]["item_id"] = "req"
        elif fault == "wrong_file":
            focus["evidence"]["slot_id"] = "email"
        elif fault == "wrong_source":
            focus["evidence"]["source_id"] = "M1"
        elif fault == "other_step":
            tip["step_id"] = focus["step_id"] = "dil_8"
        elif fault == "removed_priority":
            tip.update(verdict="omit", replacement=None)
        elif fault == "incompatible":
            focus["step_id"] = "des_3"
            other = next(row for row in answer["tips"] if row["step_id"] == "des_3")
            other.update(verdict="replace", replacement=ADVICE.copy())
        elif fault == "bad_quote":
            tip["replacement"]["why"] = 'It says "words absent from the record".'
        elif fault == "ratings":
            tip["replacement"]["line"] = "Raise your level."
        elif fault == "missing":
            answer["praise"].pop()
        else:
            answer["tips"].append(tip)
        return answer

    rows = []
    with pytest.raises(CardsError, match=r"^cards_check_failed:review:[a-z_,]+$"):
        report(world, invalid, record=rows.append)
    failed = [row for row in rows if row["stage"] == "review"]
    assert len(failed) == 1 and failed[0]["result"] == "failed"
    assert not any(word in json.dumps(rows) for word in ("Hall", "closed", "absent", "Raise"))


@pytest.mark.parametrize("title", ["request", "request.md"])
def test_a_title_only_source_cannot_support_a_result(world, title):
    evidence = deepcopy(EVIDENCE)
    evidence["sources"][0]["text"] = title

    def title_as_proof(data):
        answer = keep_review(data)
        answer["praise"][0].update(verdict="verified", evidence=dict(PROOF, source_quote=title))
        return answer

    with pytest.raises(CardsError, match="^cards_check_failed:review:evidence$"):
        report(world, title_as_proof, evidence=evidence)


def test_confirmed_warning_is_never_a_review_choice_and_always_leads(world):
    spec, session = world
    cells = deepcopy(session.cells)
    diligence = cells["diligence"]
    diligence["faults"]["dil_10"] = True
    diligence["gates"]["dil_10"] = dict(status="yes", acts=["M1"])

    def review(data):
        answer = keep_review(data)
        assert all(t["step_id"] != "dil_10" for t in answer["tips"])
        tip = next(row for row in answer["tips"] if row["step_id"] == "dis_2")
        tip.update(verdict="replace", replacement=ADVICE)
        answer["priority"] = dict(
            step_id="dis_2", evidence=dict(PROOF, missing_literal=None), impact="blocks_use"
        )
        return answer

    payload, stub = report((spec, replace(session, cells=cells)), review)
    assert len(stub.reviews) == 1 and payload.top_tip == "diligence"
    line = payload.cards["diligence"].next_step
    assert (line.step_id, line.line, line.try_message) == ("dil_10", "Do this next.", None)


def test_no_review_for_warning_alone(world):
    spec, session = world
    cell = dict(
        session.cells["diligence"],
        card_steps=[
            dict(step_id="dil_10", answer="no", acts=["M1"], tier=None),
        ],
    )
    payload, stub = report((spec, replace(session, cells={"diligence": cell})), Response(401))
    assert len(stub.bodies) == 1 and not stub.reviews
    assert payload.cards["diligence"].next_step.step_id == "dil_10"


def test_a_tip_that_already_addresses_the_blocker_can_lead_without_a_rewrite(world):
    def writer(data):
        answer = good_answer(data)
        answer["card"]["next_step"].update(ADVICE)
        return answer

    def review(data):
        answer = keep_review(data)
        answer["priority"] = correction(data)["priority"]
        return answer

    payload, _ = report(world, review, writers={"diligence": [writer]})
    assert payload.top_tip == "diligence"
    assert not payload.cards["diligence"].rewritten
    assert payload.cards["diligence"].next_step.line == ADVICE["line"]


@pytest.mark.parametrize("status", ["no", "yes", "cannot_assess", "not_applicable"])
def test_only_an_available_missed_requirement_can_replace_a_style_tip(world, status):
    spec, session = world
    cell = dict(
        session.cells["description"],
        card_steps=[
            dict(step_id="des_6", answer="no", tier="easy", acts=[]),
            dict(
                step_id="des_20", answer=status, tier="hard", acts=["M1"] if status == "yes" else []
            ),
        ],
    )
    single = (spec, replace(session, cells={"description": cell}))

    def redirect(data):
        answer = keep_review(data)
        [tip] = answer["tips"]
        assert tip["step_id"] == "des_6"
        tip.update(
            verdict="replace",
            replacement=dict(
                line="State the venue requirement before the AI drafts the plan.",
                why="The request rules out the hall in the plan.",
                try_message="Use an open venue and leave out the hall.",
            ),
        )
        answer["priority"] = dict(
            step_id="des_20", evidence=dict(PROOF, missing_literal=None), impact="blocks_use"
        )
        return answer

    if status == "no":
        payload, stub = report(single, redirect)
        step = payload.cards["description"].next_step
        assert (step.step_id, step.quote, step.act_id) == ("des_20", None, None)
        [draft] = evidence_block(stub.reviews[0])["cards"]
        assert "des_20" in draft["next_step"]["priority_steps"]
        assert next(s for s in draft["steps"] if s["step_id"] == "des_20")["credit_conditions"]
    else:
        with pytest.raises(CardsError, match="^cards_check_failed:review:priority$"):
            report(single, redirect)


@pytest.mark.parametrize("present", [False, True])
def test_missing_literal_requires_a_source_and_a_visible_file_without_it(world, present):
    facts = deepcopy(FACTS)
    facts["things_that_matter"][0]["items"][0]["condition"] = "Include the required heading."
    evidence = deepcopy(EVIDENCE)
    term = "Hall" if present else "Access code"
    instruction = f"An entry without {term} will be rejected."
    evidence["sources"][0]["text"] = instruction

    def missing(data):
        answer = correction(data)
        answer["priority"]["evidence"].update(
            source_quote=instruction, file_quotes=[], missing_literal=term
        )
        tip = next(t for t in answer["tips"] if t["step_id"] == "dil_1")
        tip["replacement"] = dict(
            line="Check the required heading against the request before sending the plan.",
            why=f"The plan lacks the required {term} heading.",
            try_message=f"Check that the plan includes the {term} heading from the request.",
        )
        return answer

    if present:
        with pytest.raises(CardsError, match="^cards_check_failed:review:priority$"):
            report(world, missing, facts=facts, evidence=evidence)
    else:
        payload, _ = report(world, missing, facts=facts, evidence=evidence)
        assert payload.top_tip == "diligence"


def test_an_unrelated_source_or_another_deliverable_cannot_supply_the_evidence(world):
    ev = deepcopy(EVIDENCE)
    for source in ev["sources"]:
        source["text"] = PROOF["source_quote"]
    ev["sources"].append(dict(ev["sources"][0], source_id="other", title="unrelated.md"))

    def wrong_source(data):
        answer = correction(data)
        answer["priority"]["evidence"]["source_id"] = "other"
        return answer

    with pytest.raises(CardsError, match="^cards_check_failed:review:priority$"):
        report(world, wrong_source, evidence=ev)
    facts = deepcopy(FACTS)
    facts["things_that_matter"][0]["items"][0]["deliverable"] = ["email"]
    with pytest.raises(CardsError, match="^cards_check_failed:review:priority$"):
        report(world, correction, evidence=ev, facts=facts)


def test_protected_text_in_a_draft_is_repaired_before_review(world):
    secret = "case-Q73"
    facts = dict(FACTS, must_not_share=[dict(markers=[secret])])

    def risky(data):
        answer = good_answer(data)
        answer["card"]["did_well"][0]["why"] = f"You cited {secret}."
        return answer

    payload, stub = report(world, keep_review, facts=facts, writers={"description": [risky]})
    assert payload.cards["description"].first_failed_checks == ("protected_value",)
    assert secret not in json.dumps(asdict(payload))
    assert secret not in json.dumps(evidence_block(stub.reviews[0])["cards"])


def test_review_cannot_introduce_a_protected_value(world):
    facts = dict(FACTS, must_not_share=[dict(markers=["token-Q41"])])

    def risky(data):
        answer = keep_review(data)
        tip = answer["tips"][0]
        tip.update(verdict="replace", replacement=dict(ADVICE, try_message="Use token-Q41."))
        return answer

    with pytest.raises(CardsError, match="^cards_check_failed:review:replacement$"):
        report(world, risky, facts=facts)


def test_failed_review_cannot_publish_unchecked_advice(world):
    with pytest.raises(CardsError, match="^cards_call_failed:review:authentication_failed$"):
        report(world, Response(401))
