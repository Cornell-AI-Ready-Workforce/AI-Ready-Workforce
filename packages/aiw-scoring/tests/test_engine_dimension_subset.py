"""A scoring unit's subset of the 4 dimensions (L760) through the engine, the record entry
and card writer B.

Synthetic values only. The 4-dimension paths keep their own tests (test_engine_score,
test_score_versions_chunks, test_cards_b); these cases show a subset scores, records and
writes cards for its dimensions alone.
"""

import dataclasses
import json

import pytest
from cards_b_fixture import CardStub, build_world, write
from test_engine_packet import A1, LABEL
from test_engine_score import LEVELS, Stub, answers, score, world
from test_score_versions_chunks import cell, entry, refused

from aiw_scoring.cards_b_select import top_tip
from aiw_scoring.engine_packet import render_packet

__all__ = ["world"]


def test_a_subset_session_judges_only_its_dimensions(world):
    _, _, inputs, _ = world
    records, task1 = inputs[A1]
    stub = Stub({dim: json.dumps(value) for dim, value in answers().items()})
    result = score(world, A1, stub, dimensions=["diligence", "description"],
                   dimension_order=["diligence", "description"])
    assert list(result.cells) == list(result.levels) == list(result.runs) == [
        "diligence", "description"]
    assert {dim: level["level"] for dim, level in result.levels.items()} == {
        "diligence": LEVELS["diligence"], "description": LEVELS["description"]}
    names = sorted(
        json.loads(raw)["response_format"]["json_schema"]["name"] for raw in stub.bodies)
    assert names == ["description_steps", "diligence_steps"]
    assert result.packet == render_packet(
        records, dimension_order="Diligence, Description", facts_label=LABEL, task1=task1)


@pytest.mark.parametrize("changes", [
    dict(dimensions=[], dimension_order=[]),
    dict(dimensions=["fluency"], dimension_order=["fluency"]),
    dict(dimensions=["description", "description"],
         dimension_order=["description", "description"]),
    dict(dimensions=["description"], dimension_order=["description", "diligence"]),
    dict(dimensions=["description", "diligence"], dimension_order=["description"]),
], ids=["empty", "unknown", "repeat", "order-wider", "order-narrower"])
def test_a_bad_subset_is_refused_before_any_call(world, changes):
    stub = Stub({})
    with pytest.raises(ValueError, match="^engine_score_dimension_order$"):
        score(world, A1, stub, **changes)
    assert stub.bodies == []


def test_a_subset_entry_records_only_its_dimensions():
    record = entry(dimensions=["description"], dimension_order=["description"],
                   cells={"description": cell()})
    assert list(record["dimensions"]) == record["dimension_order"] == ["description"]
    assert record["dimensions"]["description"] == entry()["dimensions"]["description"]


@pytest.mark.parametrize(("changes", "code"), [
    (dict(dimension_order=["description", "diligence"]), "dimension_order_invalid"),
    (dict(dimensions=["fluency"], dimension_order=["fluency"]), "dimensions_invalid"),
    (dict(dimensions=[], dimension_order=[]), "dimensions_invalid"),
], ids=["order-not-the-subset", "unknown", "empty"])
def test_a_subset_entry_outside_the_contract_is_refused(changes, code):
    subset = dict(dimensions=["description"], dimension_order=["description"])
    refused(code, entry, **(subset | changes))


def test_a_subset_entry_with_a_cell_outside_the_subset_is_refused():
    refused("dimensions_invalid", entry, dimensions=["description"],
            dimension_order=["description"])


@pytest.fixture(scope="module")
def card_world(tmp_path_factory):
    return build_world(tmp_path_factory.mktemp("subset-cards"))


def test_card_writer_b_writes_one_card_per_scored_dimension(card_world):
    spec, session = card_world
    stub = CardStub()
    one = dataclasses.replace(session, cells={"description": session.cells["description"]})
    payload = write(spec, one, stub)
    assert list(payload.cards) == ["description"] and len(stub.bodies) == 1
    assert payload.top_tip == "description"


def test_the_top_tip_reads_only_the_scored_dimensions():
    tip = top_tip({"description": 3}, {"description": "des_3"}, {"description": False})
    assert tip == "description"
    assert top_tip({"description": 3}, {"description": None}, {"description": False}) is None
