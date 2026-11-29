"""Text-free serialization preserves rich score records and actual card input blocks."""

from copy import deepcopy
from dataclasses import replace

import pytest
from cards_b_fixture import FACTS, CardStub, build_world, evidence_block, write

from aiw_scoring import engine_score
from aiw_scoring.judge_checkpoint import project_dimension, restore_dimension
from aiw_scoring.score_versions_chunks import item_names, session_entry


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    prepared = []
    original = engine_score.prepare_session
    with pytest.MonkeyPatch.context() as patch:
        def capture(*args, **kwargs):
            value = original(*args, **kwargs)
            prepared.append(value)
            return value
        patch.setattr(engine_score, "prepare_session", capture)
        spec, scored = build_world(tmp_path_factory.mktemp("checkpoint"))
    assert len(prepared) == 1
    return spec, scored, prepared[0]


@pytest.mark.parametrize("case", ["rich", "fault_focus", "requirement_focus", "cannot_assess"])
def test_round_trip_preserves_records_and_card_inputs(world, case):
    spec, scored, prepared = world
    cells = deepcopy(scored.cells)
    if case == "fault_focus":
        cells["description"]["faults"]["des_15"] = True
        cells["description"]["reasons"] = ["band", "des_15"]
        cells["description"]["gates"]["des_15"]["acts"] = ["M1"]
        cells["delegation"]["items"][0]["status"] = "yes"
        cells["delegation"]["joined_answer"]["del_choices"].append(
            dict(id="c2", decided_by=[], handed_with_basis=[]))
        graded = next(row for row in cells["discernment"]["items"] if row.get("kind") == "graded")
        graded["steps"].update(dis_9="no", dis_10="no")
        cells["discernment"]["joined_answer"]["dis_issues"][0]["closed_by"] = "open"
        cells["diligence"].update(reasons=["band", "leak_cap"], leak=True)
    elif case == "requirement_focus":
        from aiw_scoring.evidence_admission import membership_errors
        requirement = FACTS["requirements"][0]["id"]
        sources = {"dis_issues": {"membership": "things_and_requirements", "unique": True,
                                  "dimension": "discernment"}}
        assert membership_errors(sources, {"dis_issues": [{"item": requirement}]}, FACTS) == []
        cell = cells["discernment"]
        graded = next(row for row in cell["items"] if row.get("kind") == "graded")
        graded["steps"].update(dis_9="no", dis_10="no")
        cell["joined_answer"]["dis_issues"][0].update(item=requirement, closed_by="open")
    elif case == "cannot_assess":
        for cell in cells.values():
            for item in cell["items"]:
                item["status"] = "cannot_assess"
                if item.get("kind") == "graded":
                    item["steps"] = dict.fromkeys(item["steps"], "cannot_assess")
    restored = {}
    for dim, cell in cells.items():
        payload = project_dimension(dim, cell, rubric=spec, prepared=prepared, facts=FACTS)
        restored[dim] = restore_dimension(dim, payload, rubric=spec, prepared=prepared, facts=FACTS)
    fresh_wire, restored_wire = CardStub(), CardStub()
    fresh = write(spec, replace(scored, cells=cells), fresh_wire)
    recovered = write(spec, replace(scored, cells=restored), restored_wire)
    assert recovered == fresh
    assert {row["dimension"]: row for row in map(evidence_block, restored_wire.bodies)} == {
        row["dimension"]: row for row in map(evidence_block, fresh_wire.bodies)}
    options = dict(order_rule="hash", dimension_order=list(cells),
                   packet_sha256="a" * 64, names=item_names(spec))
    expected = session_entry(scored.session_id, scored.task, cells=cells, **options)
    assert session_entry(scored.session_id, scored.task, cells=restored, **options) == expected
    forbidden = {"raw_answer", "joined_answer", "notes", "quote", "prompt",
                 "certainty", "confidence"}
    def check(value):
        if isinstance(value, dict):
            assert not forbidden.intersection(value)
            for child in value.values():
                check(child)
        elif isinstance(value, list):
            for child in value:
                check(child)
    check(restored)


@pytest.mark.parametrize("change", ["unknown", "quote", "act", "focus", "focus_family"])
def test_restoration_rejects_unknown_or_nonstructural_values(world, change):
    spec, scored, prepared = world
    value = project_dimension("delegation", scored.cells["delegation"],
                              rubric=spec, prepared=prepared, facts=FACTS)
    if change == "unknown":
        value["notes"] = "PRIVATE"
    elif change == "quote":
        value["card_steps"][0]["quote"] = "PRIVATE"
    elif change == "act":
        value["card_steps"][0]["acts"] = ["PRIVATE"]
    elif change == "focus_family":
        value["card_focus_refs"]["del_6"] = FACTS["things_that_matter"][0]["items"][0]["id"]
    else:
        value["card_focus_refs"]["del_6"] = "PRIVATE"
    with pytest.raises(ValueError, match="steps_checkpoint_payload_invalid"):
        restore_dimension("delegation", value, rubric=spec, prepared=prepared, facts=FACTS)
