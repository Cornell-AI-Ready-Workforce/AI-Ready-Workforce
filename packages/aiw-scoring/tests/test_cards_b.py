"""Card writer B end to end: synthetic session, stub transport, checks, rewrite and refusals."""

import dataclasses
import json
import re
from copy import deepcopy
from types import SimpleNamespace

import pytest
from cards_b_fixture import (
    EVIDENCE,
    FACTS,
    CardStub,
    build_world,
    evidence_block,
    good_answer,
    write,
)

from aiw_scoring import cards_b_diff
from aiw_scoring.cards_b import (
    CardsPayload,
    DimensionCard,
    NextStepLine,
)
from aiw_scoring.cards_b_prompts import CardsError, load_card_prompts, render_labels
from aiw_scoring.engine_runner import Response, TransportError

CODE = re.compile(r"cards_[a-z0-9_]+(:[a-z0-9_,]+)*")
HIDDEN = {"confidence", "certainty", "tier", "guess", "lower_bound", "raw_answer", "joined_answer"}


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    return build_world(tmp_path_factory.mktemp("cards"))


def keys(node):
    if isinstance(node, dict):
        return set(node).union(*(keys(value) for value in node.values()))
    if isinstance(node, list | tuple):
        return set().union(*(keys(value) for value in node))
    return set()


def refused(code, call):
    with pytest.raises(CardsError) as caught:
        call()
    assert str(caught.value) == code
    assert CODE.fullmatch(str(caught.value))


def test_the_payload_holds_four_typed_cards_and_the_code_picks(world):
    spec, session = world
    stub = CardStub()
    payload = write(spec, session, stub)
    assert isinstance(payload, CardsPayload) and payload.version == "feedback_steps_d13_b1"
    assert list(payload.cards) == list(session.cells)
    picks = {
        dim: ([line.step_id for line in card.did_well], card.next_step.step_id, card.level)
        for dim, card in payload.cards.items()
    }
    assert picks == {
        "description": (["des_2", "des_1"], "des_3", 3),
        "delegation": (["del_6"], "del_5", 2),
        "discernment": (["dis_9", "dis_10", "dis_4"], "dis_2", 5),
        "diligence": (["dil_2", "dil_8", "dil_6"], "dil_1", 4),
    }
    assert payload.top_tip == "delegation"
    card = payload.cards["description"]
    assert isinstance(card, DimensionCard) and isinstance(card.next_step, NextStepLine)
    assert card.did_well[0].act_id == "M1" and card.did_well[0].quote == "Draft"
    assert not card.rewritten and card.first_failed_checks == ()
    assert len(stub.bodies) == 4 and not stub.reviews
    assert not keys(dataclasses.asdict(payload)) & HIDDEN


def test_the_request_body_and_data_block(world):
    spec, session = world
    stub = CardStub()
    write(spec, session, stub, max_workers=1)
    prompts = load_card_prompts(any_time=False)
    body = json.loads(stub.bodies[0])
    assert list(body) == ["model", "messages", "response_format", "reasoning_effort", "metadata"]
    assert (body["model"], body["reasoning_effort"]) == ("synthetic-model", "medium")
    assert body["response_format"]["json_schema"]["name"] == "feedback_assistant_cards"
    assert body["response_format"]["json_schema"]["strict"] is True
    system, user = (message["content"] for message in body["messages"])
    rules = render_labels(prompts.rules, EVIDENCE["feedback_labels"])
    assert "name the file by its label: your plan or your email.\n" in rules
    assert system.startswith(
        "## Rules\n" + rules + "\nWrite for the reader of the plan and the email.\n"
    )
    assert system.endswith("## Output\n" + prompts.output)
    assert user.startswith("\n## Evidence\n") and user.endswith("\n## Task\n" + prompts.request)
    data = evidence_block(stub.bodies[0])
    assert data["dimension"] == "description" and data["first_ai_output"] == "R2"
    step_ids = [step["step_id"] for step in data["steps"]]
    schema = body["response_format"]["json_schema"]["schema"]
    line = schema["properties"]["card"]["properties"]["did_well"]["items"]
    assert line["properties"]["step_id"]["enum"] == step_ids
    acts = {act["id"]: act for act in data["acts"]}
    assert acts["R1"]["header"] == "the plan · starting template"
    assert acts["F2"]["header"] == "Person viewed request (preview)"
    assert (acts["R3"]["person_text"], acts["M2"]["person_text"]) == ("Cost", "The hall.")
    assert acts["P1"]["person_text"] is None and acts["D1"]["kind"] == "deliverable_choice"
    assert not re.search(r"`[0-9a-f-]{36}`|sources/|plan\.md", json.dumps(data))
    assert set(data["facts"]) == {
        "open_choices",
        "things_that_matter",
        "requirements",
        "headcount",
        "cost_formula",
    }
    assert data["facts"]["open_choices"][0]["settling_sources"] == ["request"]
    assert data["final_files"] == [
        dict(slot_id="plan", name="the plan", text="# Plan\n1. Hall\n2. Cost")
    ]
    for raw in stub.bodies:
        assert not keys(evidence_block(raw)) & HIDDEN
        assert b"Synthetic notes" not in raw


def test_step_acts_keep_person_acts_only(world):
    spec, session = world
    cells = deepcopy(session.cells)
    cells["diligence"]["items"][2]["acts"] = ["F1", "D1", "A2", "R3", "S", "P1"]
    stub = CardStub()
    write(spec, dataclasses.replace(session, cells=cells), stub)
    data = next(
        evidence_block(raw)
        for raw in stub.bodies
        if evidence_block(raw)["dimension"] == "diligence"
    )
    assert {step["step_id"]: step["acts"] for step in data["steps"]}["dil_6"] == [
        "F1",
        "R3",
        "S",
        "P1",
    ]


def bad_steps(data):
    answer = good_answer(data)
    answer["card"]["did_well"].reverse()
    return answer


def bad_quote(data):
    answer = good_answer(data)
    answer["card"]["did_well"][0]["quote"] = "words the person never wrote"
    return answer


def bad_unfinished(data):
    answer = good_answer(data)
    answer["card"]["did_well"][0]["why"] = "Opening the file let you read the AI's "
    return answer


def bad_shape(_data):
    return "not json"


def test_invalid_praise_does_not_hide_valid_lines_or_trigger_review(world):
    stub = CardStub({"description": [bad_quote]})
    report = write(*world, stub)
    card = report.cards["description"]
    assert [line.step_id for line in card.did_well] == ["des_1"]
    assert card.next_step.step_id == "des_3"
    assert len(stub.bodies) == 4 and not stub.reviews


def test_unusable_answer_twice_leaves_other_skills_and_scores_intact(world):
    stub = CardStub({"description": [bad_shape, bad_shape]})
    before = deepcopy(world[1].cells)
    report = write(*world, stub)
    assert world[1].cells == before
    assert (
        not report.cards["description"].did_well and report.cards["description"].next_step is None
    )
    assert all(card.did_well for dim, card in report.cards.items() if dim != "description")
    assert len(stub.bodies) == 5 and not stub.reviews


def test_rewrite_omits_an_unparseable_answer(world):
    stub = CardStub({"description": [bad_shape, good_answer]})
    report = write(*world, stub, max_workers=1)
    assert report.cards["description"].rewritten
    assert "previous_answer" not in evidence_block(stub.bodies[1])


def test_protected_text_is_not_published(world):
    secret = "case-Q73"

    def risky(data):
        answer = good_answer(data)
        answer["card"]["did_well"][0]["why"] = f"You cited {secret}."
        return answer

    report = write(
        *world,
        CardStub({"description": [risky]}),
        facts=dict(FACTS, must_not_share=[dict(markers=[secret])]),
    )
    assert secret not in json.dumps(dataclasses.asdict(report))
    assert len(report.cards["description"].did_well) == 1


def cite_r3(quote):
    """The next step answers the person edit R3 (person_text "Cost") with this quote."""

    def reply(data):
        answer = good_answer(data)
        answer["card"]["next_step"].update(act_id="R3", quote=quote)
        return answer

    return reply


def test_above_the_pair_cap_an_edit_gives_no_quote(world, monkeypatch):
    """Above PAIR_CAP, R3 keeps its diff but has no person_text: a line may still cite it
    with quote null, and a quote from it fails quote_field."""
    spec, session = world
    payload = write(spec, session, CardStub({"description": [cite_r3("Cost")]}), max_workers=1)
    assert payload.cards["description"].next_step.quote == "Cost"
    monkeypatch.setattr(cards_b_diff, "PAIR_CAP", 1)
    stub = CardStub({"description": [cite_r3(None)]})
    payload = write(spec, session, stub, max_workers=1)
    act = next(act for act in evidence_block(stub.bodies[0])["acts"] if act["id"] == "R3")
    assert (act["kind"], act["added"], act["person_text"]) == ("person_edit", "2. Cost", None)
    assert payload.cards["description"].next_step.act_id == "R3"
    stub = CardStub({"description": [cite_r3("Cost"), cite_r3("Cost")]})
    card = write(spec, session, stub, max_workers=1).cards["description"]
    assert card.next_step is None and card.did_well


def test_reversed_praise_drops_out_of_order_lines(world):
    stub = CardStub({"discernment": [bad_steps]})
    card = write(*world, stub).cards["discernment"]
    assert [line.step_id for line in card.did_well] == ["dis_4"]
    assert not card.rewritten


def test_rows_reach_record_without_text(world):
    spec, session = world
    rows = []
    write(spec, session, CardStub({"diligence": [bad_shape]}), record=rows.append)
    assert len(rows) == 5
    results = sorted((row["dimension"], row["stage"], row["result"]) for row in rows)
    assert ("diligence", "initial", "invalid") in results
    assert ("diligence", "rewrite", "accepted") in results
    assert all(stage != "review" for _, stage, _ in results)
    assert "words the person never wrote" not in json.dumps(rows)


@pytest.mark.parametrize(
    "reply, failure",
    [
        (Response(500), "transport"),
        (Response(401), "authentication_failed"),
        (Response(400), "http_error"),
        (TransportError("ConnectionError"), "transport"),
    ],
)
def test_a_failed_call_refuses_with_the_engine_failure(world, reply, failure):
    spec, session = world
    stub = CardStub({"description": [reply] * 10})
    refused(
        f"cards_call_failed:description:{failure}",
        lambda: write(spec, session, stub, max_workers=1),
    )


def test_an_empty_reply_counts_as_a_shape_failure(world):
    spec, session = world
    empty = Response(200, b'{"choices": []}')
    stub = CardStub({"delegation": [empty, empty]})
    card = write(spec, session, stub).cards["delegation"]
    assert card.rewritten and not card.did_well and card.next_step is None


@pytest.mark.parametrize("reverse", [False, True])
def test_parallel_calls_outrank_failed_checks_in_session_order(world, reverse):
    spec, session = world
    if reverse:
        session = dataclasses.replace(session, cells=dict(reversed(session.cells.items())))
    stub = CardStub(
        {
            "description": [bad_shape, bad_shape],
            "delegation": [Response(503)] * 4,
            "discernment": [Response(400)],
            "diligence": [bad_shape, bad_shape],
        }
    )
    failure = "discernment:http_error" if reverse else "delegation:transport"
    refused(f"cards_call_failed:{failure}", lambda: write(spec, session, stub))
    assert len(stub.bodies) == 9


def test_parallel_card_failures_cannot_hide_an_observer_error(world):
    spec, session = world
    stub = CardStub({"description": [bad_shape, bad_shape], "delegation": [Response(400)]})

    def observe(dimension, stage, nonce):
        if dimension == "diligence":
            raise RuntimeError("observer_failed")

    with pytest.raises(RuntimeError, match="^observer_failed$"):
        write(spec, session, stub, observe_call=observe)


def test_a_card_with_no_line_makes_no_call(world, caplog):
    spec, session = world
    cells = deepcopy(session.cells)
    for item in cells["delegation"]["items"]:
        item["status"] = "cannot_assess"
    stub = CardStub()
    with caplog.at_level("INFO", logger="aiw_scoring.cards_b"):
        payload = write(spec, dataclasses.replace(session, cells=cells), stub)
    assert "within=47 total=47 share=1.000 target=0.80" in caplog.text
    card = payload.cards["delegation"]
    assert (card.did_well, card.next_step, card.review_conflicts) == ((), None, ())
    assert len(stub.bodies) == 3
    assert payload.top_tip == "description"


def test_a_session_with_no_line_logs_a_full_share(world, caplog):
    spec, session = world
    cells = deepcopy(session.cells)
    for cell in cells.values():
        for item in cell["items"]:
            item["status"] = "cannot_assess"
            if item.get("kind") == "graded":
                item["steps"] = dict.fromkeys(item["steps"], "cannot_assess")
    stub = CardStub()
    with caplog.at_level("INFO", logger="aiw_scoring.cards_b"):
        payload = write(spec, dataclasses.replace(session, cells=cells), stub)
    assert (len(stub.bodies), len(stub.reviews), payload.top_tip) == (0, 0, None)
    assert [record.getMessage() for record in caplog.records] == [
        "feedback_plain_language purpose=feedback_assistant_cards within=0 total=0 share=1.000 "
        "target=0.80"
    ]


def test_a_fault_next_step_wins_the_top_tip_tie(world):
    """Owner pick P2 B: description ties delegation on level 2, and its next step is a fault."""
    spec, session = world
    cells = deepcopy(session.cells)
    cell = cells["description"]
    cell.update(level=2, reasons=[*cell["reasons"], "des_15"])
    cell["faults"]["des_15"] = True
    payload = write(spec, dataclasses.replace(session, cells=cells), CardStub())
    assert payload.cards["description"].next_step.step_id == "des_15"
    assert payload.cards["delegation"].level == 2
    assert payload.top_tip == "description"


def test_the_session_logs_one_line_with_the_summed_limit_counts(world, caplog):
    """Owner pick G3 C: one LIVE-format log line per session, counts only; no rewrite."""
    spec, session = world
    words = " ".join(["word"] * 20)

    def loose(data):
        answer = good_answer(data)
        answer["card"]["did_well"][0].update(
            line=f"Then {words} word word word word word. More words.", why="It helped. It did."
        )
        answer["card"]["next_step"].update(
            line=f"Do {words}.", try_message=f"Ask. Check. Send {words}."
        )
        return answer

    stub = CardStub({"delegation": [loose]})
    with caplog.at_level("INFO", logger="aiw_scoring.cards_b"):
        payload = write(spec, session, stub)
    assert not payload.cards["delegation"].rewritten and len(stub.bodies) == 4
    # description 13 of 13, delegation 4 of 11, discernment 17 of 17, diligence 17 of 17.
    assert [record.getMessage() for record in caplog.records] == [
        "feedback_plain_language purpose=feedback_assistant_cards within=51 total=58 "
        "share=0.879 target=0.80"
    ]
    assert "word" not in caplog.text


def changed(mapping, path, value):
    result = deepcopy(mapping)
    node = result
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return result


@pytest.mark.parametrize(
    "code, changes",
    [
        ("cards_binding_required", dict(rubric=SimpleNamespace(binding=None))),
        ("cards_argument_invalid", dict(model=" ")),
        ("cards_argument_invalid", dict(reasoning_effort="")),
        ("cards_argument_invalid", dict(writing_standard=None)),
        ("cards_argument_invalid", dict(max_workers=0)),
        ("cards_argument_invalid", dict(jitter=lambda low, _high: low)),
        ("cards_argument_invalid", dict(jitter_seed=7)),
        ("cards_argument_invalid", dict(step_questions=None)),
        ("cards_argument_invalid", dict(step_questions={"des_1": " "})),
        ("cards_argument_invalid", dict(step_questions={1: "Question?"})),
        ("cards_evidence_invalid", dict(evidence={**EVIDENCE, "extra": 1})),
        ("cards_evidence_invalid", dict(evidence=changed(EVIDENCE, ["sources", 0, "text"], 1))),
        (
            "cards_feedback_labels_invalid:deck_label",
            dict(evidence=changed(EVIDENCE, ["final_files", 0, "role"], "deck")),
        ),
        (
            "cards_feedback_label_invalid:primary_label",
            dict(evidence=changed(EVIDENCE, ["feedback_labels", "primary_label"], "Plan")),
        ),
        (
            "cards_final_files_mismatch",
            dict(evidence=changed(EVIDENCE, ["final_files", 0, "revision_id"], "other")),
        ),
        (
            "cards_facts_invalid",
            dict(facts=changed(FACTS, ["sources", 0, "title"], "sources/unknown.md")),
        ),
        ("cards_facts_invalid", dict(facts=changed(FACTS, ["headcount"], 12))),
        (
            "cards_facts_invalid",
            dict(facts={**FACTS, "open_choices": [{"id": "c1", "name": "Venue"}]}),
        ),
    ],
)
def test_bad_inputs_refuse_before_any_call(world, code, changes):
    spec, session = world
    stub = CardStub()
    refused(code, lambda: write(spec, session, stub, **changes))
    assert stub.bodies == []


@pytest.mark.parametrize(
    "code, dim, edit",
    [
        ("cards_cell_missing:diligence", "diligence", lambda cell: None),
        ("cards_level_invalid:discernment", "discernment", lambda cell: {**cell, "level": None}),
        (
            "cards_step_act_unknown",
            "description",
            lambda cell: changed(cell, ["items", 0, "acts"], ["M9"]),
        ),
        (
            "cards_cell_invalid",
            "description",
            lambda cell: changed(cell, ["items", 0, "status"], "maybe"),
        ),
    ],
)
def test_bad_cells_refuse_before_any_call(world, code, dim, edit):
    spec, session = world
    cells = {**session.cells, dim: edit(session.cells[dim])}
    stub = CardStub()
    refused(code, lambda: write(spec, dataclasses.replace(session, cells=cells), stub))
    assert stub.bodies == []
