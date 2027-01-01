"""Keep valid evidence across the two writer answers."""

from copy import deepcopy
from dataclasses import replace

import pytest
from cards_b_fixture import CardStub, build_world, good_answer, write

from aiw_scoring.cards_b_prompts import CardsError
from aiw_scoring.engine_runner import Response, TransportError


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    return build_world(tmp_path_factory.mktemp("recovery"))


def test_tip_rewrite_fills_only_missing_lines(world):
    def first(data):
        answer = good_answer(data)
        answer["card"]["next_step"] = None
        answer["card"]["did_well"].pop()
        return answer

    def rewrite(data):
        answer = good_answer(data)
        answer["card"]["did_well"][0]["quote"] = None
        return answer

    stub = CardStub({"description": [first, rewrite]})
    card = write(*world, stub).cards["description"]
    assert card.rewritten and card.next_step.step_id == "des_3"
    assert [line.step_id for line in card.did_well] == ["des_2", "des_1"]
    assert card.did_well[0].quote == "Draft"
    assert len(stub.bodies) == 5


def test_allowed_empty_praise_is_not_a_failure(world, monkeypatch, caplog):
    monkeypatch.setattr("aiw_scoring.cards_b_data.pick_next_step", lambda *args, **kwargs: None)

    def omit(data):
        answer = good_answer(data)
        answer["card"]["did_well"] = []
        return answer

    stub = CardStub({dim: [omit, omit] for dim in world[1].cells})
    report = write(*world, stub)
    assert len(stub.bodies) == 4
    assert not report.failed_dimensions and report.top_tip is None
    assert caplog.messages.count("writer_omission dimension=description step_id=des_2") == 1


@pytest.mark.parametrize("second", [good_answer, lambda _: "{}", Response(400)])
def test_disclosure_rewrite_keeps_first_praise_even_if_rewrite_fails(world, second):
    spec, session = world
    cells = deepcopy(session.cells)
    cells["diligence"]["faults"]["dil_10"] = True
    cells["diligence"]["gates"]["dil_10"] = dict(status="yes", acts=["M1"])

    def invalid_warning(data):
        answer = good_answer(data)
        answer["card"]["next_step"]["try_message"] = answer["card"]["next_step"]["line"]
        return answer

    stub = CardStub({"diligence": [invalid_warning, second]})
    report = write(spec, replace(session, cells=cells), stub, last_attempt=True)
    card = report.cards["diligence"]
    assert len(stub.bodies) == 5 and card.did_well and not report.failed_dimensions
    if second is good_answer:
        assert card.next_step.step_id == "dil_10" and report.top_tip == "diligence"
    else:
        assert card.next_step is None


@pytest.mark.parametrize("invalid_count", [1, 2])
def test_praise_only_rewrites_when_every_line_fails(world, monkeypatch, invalid_count):
    monkeypatch.setattr("aiw_scoring.cards_b_data.pick_next_step", lambda *args, **kwargs: None)

    def invalid_praise(data):
        answer = good_answer(data)
        for line in answer["card"]["did_well"][:invalid_count]:
            line["why"] = ""
        return answer

    stub = CardStub({"description": [invalid_praise]})
    report = write(*world, stub)
    card = report.cards["description"]
    assert not report.failed_dimensions
    assert card.rewritten == (invalid_count == 2)
    assert len(stub.bodies) == (5 if card.rewritten else 4)
    assert len(card.did_well) == (2 if card.rewritten else 1)


def test_rewrite_and_log_identify_original_praise_position(world, caplog):
    def bad_third_line(data):
        answer = good_answer(data)
        answer["card"]["did_well"][2]["quote"] = "unrelated"
        answer["card"]["next_step"] = None
        return answer

    def rewrite(data):
        assert "card.did_well[2].quote" in {item["field"] for item in data["failed_checks"]}
        return good_answer(data)

    stub = CardStub({"discernment": [bad_third_line, rewrite]})
    assert write(*world, stub).cards["discernment"].rewritten
    assert "field=card.did_well[2].quote" in caplog.text


@pytest.mark.parametrize(
    "fatal", [Response(401), Response(403), TransportError("TLS", certificate=True)]
)
def test_fatal_errors_still_stop_the_last_attempt(world, fatal):
    stub = CardStub({"description": [fatal]})
    with pytest.raises(CardsError, match=":(authentication_failed|tls_verify_failed)$"):
        write(*world, stub, last_attempt=True)


def test_omission_is_logged_once_across_rewrite(world, caplog):
    def omit(data):
        answer = good_answer(data)
        answer["card"]["did_well"].pop(0)
        answer["card"]["next_step"] = None
        return answer

    stub = CardStub({"description": [omit, omit]})
    write(*world, stub)
    assert caplog.messages.count("writer_omission dimension=description step_id=des_2") == 1
