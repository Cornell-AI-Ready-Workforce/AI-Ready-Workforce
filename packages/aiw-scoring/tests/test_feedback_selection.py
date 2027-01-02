"""Coaching choices on validated grades."""
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest
from cards_b_fixture import FACTS, CardStub, build_world, evidence_block, good_answer, write

from aiw_scoring.cards_b_checks import validate_answer
from aiw_scoring.cards_b_data import Step, card_steps, pick_did_well, pick_next_step, top_tip


@pytest.mark.parametrize(("levels", "tips", "expected"), [
    ((2, 5, 3, 3), ("del_5", "des_16", "dis_1", "dil_7"), "discernment"),
    ((5, 2, 1, 2), ("del_11", "des_16", "dis_2", "dil_1"), "discernment"),
    ((2, 5, 3, 3), ("del_5", None, None, "dil_7"), "diligence"),
    ((2, 5, 3, 3), ("del_5", None, None, None), "delegation"),
])
def test_practice_tip_uses_only_surviving_cards(levels, tips, expected):
    order = ("delegation", "description", "discernment", "diligence")
    assert top_tip(dict(zip(order, levels, strict=True)), dict(zip(order, tips, strict=True)),
                   dict.fromkeys(order, False), prefer_practice=True) == expected


def test_practice_tip_keeps_disclosure_and_faults_first():
    levels = dict(delegation=1, description=3, diligence=4)
    tips = dict(delegation="del_6", description="des_15", diligence="dil_1")
    faults = dict(delegation=False, description=True, diligence=False)
    assert top_tip(levels, tips, faults, prefer_practice=True) == "description"
    assert top_tip(levels, tips | {"diligence": "dil_10"}, faults | {"diligence": True},
                   prefer_practice=True) == "diligence"


def test_recovery_day_highlights_a_practice_tip_only_on_draft_16_task_one(tmp_path):
    spec, session = build_world(tmp_path)
    binding = replace(spec.binding, specification={
        **spec.binding.specification, "scenario_id": "recovery_day", "rubric_revision": "draft_16",
    })
    recovery = replace(spec, binding=binding)
    report = write(recovery, session, CardStub(), panel_study=True)
    assert report.top_tip == "description"
    ordinary = write(recovery, session, CardStub())
    assert ordinary.top_tip == "delegation"
    assert report.cards == ordinary.cards
    assert write(spec, session, CardStub(), panel_study=True).top_tip == "delegation"
    second = write(recovery, replace(session, task=2), CardStub(), panel_study=True)
    assert second.top_tip == "delegation"


@pytest.mark.parametrize(("status", "expected"), [
    ("no", "dis_1"), ("yes", "dis_2"), ("cannot_assess", "dis_2"), ("not_applicable", "dis_2"),
])
def test_practice_tip_questions_a_claim_only_for_a_missed_check(tmp_path, status, expected):
    spec, session = build_world(tmp_path)
    binding = replace(spec.binding, specification={
        **spec.binding.specification, "scenario_id": "recovery_day", "rubric_revision": "draft_16",
    })
    cell = session.cells["discernment"]
    cell.update(level=1, items=[
        dict(id="dis_1", status=status, tier="hard", acts=[]),
        dict(id="dis_2", status="no", tier="medium", acts=[]),
    ])
    stub = CardStub()
    report = write(replace(spec, binding=binding), session, stub, panel_study=True)
    assert report.top_tip == "discernment"
    assert report.cards["discernment"].next_step.step_id == expected
    assert len(stub.bodies) == 4


@pytest.mark.parametrize("key", ["dis_13", "dis_14", "dil_8"])
def test_hand_edit_is_only_for_credit(key):
    missed = Step(key, "no", (), "easy")
    assert pick_next_step([missed], any_time=False) is None
    assert pick_next_step([missed, Step("other", "no", (), "hard")], any_time=False) == "other"
    assert pick_did_well([replace(missed, answer="yes")]) == [key]


@pytest.mark.parametrize("sharing", [False, True])
def test_privacy_order_and_top_tip(sharing):
    gates = {key: {"acts": []} for key in ("dil_5", "dil_10", "other")}
    cell = dict(items=[], reasons=["other"], leak=True, gates=gates,
                faults={"other": True, "dil_10": sharing})
    steps = card_steps(cell, {})
    assert steps.count(Step("dil_5", "no", (), None)) == 1
    tip = pick_next_step(steps, any_time=False)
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
    data = make_data("diligence", cell,
                     acts=[dict(id=k, kind="ai_revision") for k in refs],
                     final_texts={"a": ("", "R2"), "b": ("", "R3")}, evidence=evidence,
                     facts_block={}, questions=step_questions(),
                     rubric=SimpleNamespace(tiers={}, description_any_time=False), facts={})
    assert data["steps"][0]["acts"] == [] and not data["did_well_steps"]
    assert data["next_step"].get("affected_files") == expected
    assert ("affected_files" in data["next_step"]) == bool(expected)


@pytest.mark.parametrize("missed, early, anytime", [
    ([3, 6, 16, 20], 3, 16),
    ([3, 6, 20], 3, 20),
    ([3, 6], 3, 6),
    ([3], 3, 3),
    ([6, 16], 6, 16),
    ([], None, None),
])
def test_description_priority(missed, early, anytime):
    steps = [Step(f"des_{key}", "no", (), "medium") for key in missed]
    steps.append(Step("des_1", "cannot_assess", (), "easy"))
    steps.append(Step("des_2", "not_applicable", (), "hard"))
    for policy, expected in ((False, early), (True, anytime)):
        assert pick_next_step(steps, any_time=policy) == (f"des_{expected}" if expected else None)


def test_any_time_respects_tiers_and_faults():
    steps = [Step("des_2", "no", (), "hard"), Step("des_16", "no", (), "medium")]
    assert pick_next_step(steps, any_time=True) == "des_16"
    steps.append(Step("des_1", "no", (), "easy"))
    assert pick_next_step(steps, any_time=True) == "des_1"
    steps.append(Step("des_18", "no", (), None))
    assert pick_next_step(steps, any_time=True) == "des_18"


@pytest.mark.parametrize("removed", [(), ("des_3", "des_20")])
def test_any_time_writer(tmp_path, removed):
    from test_library_s4 import s4_unit

    rubric = s4_unit(False, removed=removed).rubric
    _, session = build_world(tmp_path)
    cell = session.cells["description"]
    cell["items"] = [dict(id=key, status="no", tier="medium", acts=[])
                     for key in ("des_3", "des_6", "des_16", "des_20") if key not in removed]
    stub = CardStub({"description": [lambda data: "{}"]})
    write(rubric, replace(session, cells={"description": cell}), stub)
    initial, rewrite = stub.bodies
    for body in (initial, rewrite):
        assert b"before_first_ai_revision_of_target_file" not in body
        assert b"put your own example in your first message" not in body
        system = json.loads(body)["messages"][0]["content"]
        assert "next_step, right (des_16)" in system
        assert "When next_step is des_16" in system
    data = evidence_block(initial)
    assert data["next_step"]["step_id"] == "des_16"
    conditions = {row["step_id"]: row.get("credit_conditions") for row in data["steps"]}
    rule = conditions["des_16"]
    assert rule["names_the_thing_the_work_must_meet"]
    assert rule["asking_only_to_include_content_counts"] is False
    assert rule["setting_length_form_or_style_counts"] is False
    assert not rule["asking_for_a_check_counts"]
    assert not rule["setting_a_criterion_for_an_open_decision_counts"]
    assert rule["excluded_decisions"]
    if not removed:
        for key in ("des_3", "des_20"):
            assert conditions[key]["excluded_decisions"] == rule["excluded_decisions"]
            assert conditions[key]["requires_content_beyond_brief"] == (key == "des_3")


def test_s3_without_description_keeps_early_policy():
    from test_library_s3 import (
        BINDING,
        RUBRIC,
        compile_unit,
        load_entries,
        load_snapshot,
        selected_files,
    )

    dimensions = ("discernment", "diligence")
    entries = load_entries(snapshot=load_snapshot("s3"))
    removed = {key for key, entry in entries.items() if entry["dimension"] not in dimensions}
    rubric = compile_unit(selected_files(removed), RUBRIC, BINDING, dimensions).rubric
    assert all(row["dimension"] != "description" for row in rubric.specification["items"])
    assert rubric.description_any_time is False


@pytest.mark.parametrize("target", ["des_3", "des_20"])
@pytest.mark.parametrize("early", [True, False])
def test_content_tip_uses_bound_timing_and_excludes_decisions(tmp_path, target, early):
    spec, session = build_world(tmp_path)
    if not early:
        from test_library_s4 import s4_unit
        spec = s4_unit(False).rubric
    cell = session.cells["description"]
    cell["items"] = [
        dict(id="des_1", status="yes", tier="easy", acts=["M1"]),
        dict(id=target, status="no", tier="medium", acts=[]),
    ]
    # The choice is absent from the brief. Deciding it still cannot earn either content step.
    choice = {
        **FACTS["open_choices"][0],
        "name": "Breaks",
        "principal_part": "the length of each break",
    }
    facts = {**FACTS, "open_choices": [choice]}
    stub = CardStub()
    result = write(
        spec, replace(session, cells={"description": cell}), stub, facts=facts
    )
    [body] = stub.bodies
    data = evidence_block(body)
    assert result.cards["description"].next_step.step_id == target
    instruction, content = data["steps"]
    assert "credit_conditions" not in instruction
    conditions = content["credit_conditions"]
    assert conditions["excluded_decisions"] == [
        {"name": "Breaks", "principal_part": "the length of each break"}
    ]
    assert conditions["choosing_an_ai_option_counts"] is False
    assert conditions["setting_length_form_or_style_counts"] is False
    assert conditions["requires_content_beyond_brief"] is (target == "des_3")
    assert conditions.get("before_first_ai_revision_of_target_file") is (True if early else None)


def _praise_refs(dim, case):
    from copy import deepcopy

    from test_engine_draft13 import RUBRIC, score

    from aiw_scoring.judge_checkpoint import project_dimension
    from aiw_scoring.rubric import load_rubric

    rubric = load_rubric(RUBRIC)
    cell = score(rubric, dim, case)
    before = deepcopy(cell)
    saved = project_dimension(
        dim, cell, rubric=rubric,
        prepared=SimpleNamespace(parsed=case["packet"]), facts=case["facts"],
    )
    assert card_steps(saved, rubric.tiers) == card_steps(cell, rubric.tiers)
    assert cell == before
    return {s.step_id: set(s.acts) for s in card_steps(saved, rubric.tiers) if s.answer == "yes"}


def test_raised_and_closed_issues_have_distinct_evidence():
    from draft7_fixture import issue
    from test_engine_draft13 import case_for

    case = case_for("discernment")
    case["answers"]["discernment"]["dis_issues"] = [
        issue(raised="M4", closed="M5"),
        issue(item="T2", raised="M1"),
    ]
    refs = _praise_refs("discernment", case)
    assert refs["dis_9"] == {"M4", "M5"}
    assert refs["dis_8"] == {"M1", "M4"}
    assert "dis_10" not in refs


def test_same_message_can_raise_an_open_issue_and_a_closed_one():
    from draft7_fixture import issue
    from test_engine_draft13 import case_for

    case = case_for("discernment")
    case["answers"]["discernment"]["dis_issues"] = [
        issue(raised="M2", closed="R2"),
        issue(item="T2", raised="M2"),
    ]
    refs = _praise_refs("discernment", case)
    assert "M2" in refs["dis_8"] & refs["dis_9"]


def test_a_neutral_edit_cannot_stand_for_an_improvement():
    from test_engine_draft13 import case_for

    case = case_for("diligence", 5)
    trace = case["packet"]["trace"]
    edit = next(row for row in trace if row["id"] == "R3")
    trace.insert(trace.index(edit), dict(edit, id="R4", body="Reformatted heading"))
    case["answers"]["diligence"]["dil_hand_edits"].append(
        dict(act="R4", effect="neither", tie=None)
    )
    refs = _praise_refs("diligence", case)
    assert refs["dil_8"] == {"R3"}
    assert {"R3", "R4"} <= refs["dil_6"]
