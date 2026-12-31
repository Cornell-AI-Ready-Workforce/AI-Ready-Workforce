"""Coaching choices on validated grades."""
import json
from dataclasses import replace

import pytest
from cards_b_fixture import CardStub, build_world, evidence_block, good_answer, write

from aiw_scoring.cards_b_checks import validate_answer
from aiw_scoring.cards_b_data import Step, card_steps, pick_did_well, pick_next_step, top_tip


@pytest.mark.parametrize("key", ["dis_13", "dis_14", "dil_8"])
def test_hand_edit_is_only_for_credit(key):
    missed = Step(key, "no", (), "easy")
    assert pick_next_step([missed]) is None
    assert pick_next_step([missed, Step("other", "no", (), "hard")]) == "other"
    assert pick_did_well([replace(missed, answer="yes")]) == [key]


@pytest.mark.parametrize("sharing", [False, True])
def test_privacy_order_and_top_tip(sharing):
    gates = {key: {"acts": []} for key in ("dil_5", "dil_10", "other")}
    cell = dict(items=[], reasons=["other"], leak=True, gates=gates,
                faults={"other": True, "dil_10": sharing})
    steps = card_steps(cell, {})
    assert steps.count(Step("dil_5", "no", (), None)) == 1
    tip = pick_next_step(steps)
    assert tip == ("dil_10" if sharing else "dil_5")
    assert top_tip({"description": 1, "diligence": 4}, {"description": "des_3", "diligence": tip},
                   {"description": False, "diligence": True}) == "diligence"


@pytest.mark.parametrize("refs,combined", [(["M1", "A1"], True), (["A1"], False)])
def test_praise_compares_only_citable_person_actions(tmp_path, refs, combined):
    spec, session = build_world(tmp_path)
    cell = session.cells["diligence"]
    for item in cell["items"]:
        item.update(status="no")
        if item["id"] in ("dil_1", "dil_9"):
            acts = ["M1"] if combined and item["id"] == "dil_9" else refs
            item.update(status="yes", acts=acts)
    stub = CardStub()
    write(spec, replace(session, cells={"diligence": cell}), stub)
    picked = evidence_block(stub.bodies[0])["did_well_steps"]
    assert set(picked) == ({"dil_9"} if combined else {"dil_1", "dil_9"})


@pytest.mark.parametrize("key", ["dil_5", "dil_10"])
def test_privacy_fields_are_null(tmp_path, key):
    spec, session = build_world(tmp_path)
    cell = session.cells["diligence"]
    cell.update(leak=True, reasons=["leak_cap"])
    cell["faults"]["dil_10"] = key == "dil_10"
    cell["gates"]["dil_10"] = dict(status="yes", acts=["M1"])
    stub = CardStub()
    write(spec, replace(session, cells={"diligence": cell}), stub)
    data = evidence_block(stub.bodies[0])
    answer = good_answer(data)
    line = answer["card"]["next_step"]
    assert line["step_id"] == key
    assert sum(row["step_id"] == "dil_5" for row in data["steps"]) == 1
    line.update(act_id="M1", quote="Draft", try_message=line["line"])
    _, failures = validate_answer(json.dumps(answer), data, lambda _: None)
    assert {f["field"] for f in failures} == {"card.next_step.quote", "card.next_step.try_message"}
    title = data["final_files"][0]["name"]
    data["sources"][0]["text"] = title
    line.update(quote=None, try_message=None, why=f'"{title}".')
    _, failures = validate_answer(json.dumps(answer), data, lambda _: None)
    assert not failures


@pytest.mark.parametrize("refs,expected", [
    (["R2"], ["the plan"]), (["R3"], ["the email"]),
    (["R3", "R2"], ["the plan", "the email"]), (["R1"], None),
])
def test_writer_names_cited_files_without_exposing_ai_acts(refs, expected):
    from aiw_scoring.cards_b_data import make_data
    from aiw_scoring.cards_b_prompts import step_questions

    cell = dict(level=2, items=[], reasons=[], faults={}, leak=True,
                gates={"dil_5": {"acts": refs}}, card_focus_refs={})
    evidence = dict(task_prompt="", sources=[], feedback_labels=dict(
        primary_label="plan", email_label="email", primary_source_label="request"),
        final_files=[dict(slot_id="a", role="primary", revision_id="r2"),
                     dict(slot_id="b", role="email", revision_id="r3")])
    data = make_data("diligence", cell, acts=[dict(id=k, kind="ai_revision") for k in refs],
                     final_texts={"a": ("", "R2"), "b": ("", "R3")}, evidence=evidence,
                     facts_block={}, questions=step_questions(), tiers={}, facts={})
    assert data["steps"][0]["acts"] == [] and not data["did_well_steps"]
    assert data["next_step"].get("affected_files") == expected
    assert ("affected_files" in data["next_step"]) == bool(expected)
