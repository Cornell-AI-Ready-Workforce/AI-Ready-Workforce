"""Reduced judge answers reach validation, scoring, cards and checkpoint projection."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import unit_fixture
from library_fixture import acme_files, library_files, library_unit
from test_engine_packet import A1, write_snapshot
from test_engine_score import COHORT, snapshot_rows
from unit_fixture import BINDING, RUBRIC

from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.engine_score import check_facts, facts_overlay, prepare_session
from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.judge_checkpoint import project_dimension
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.step_schema import compile_prompt
from aiw_scoring.step_validation_v6 import validate_v6
from aiw_scoring.unit import compile_unit


def world(tmp_path, resolved):
    rows = snapshot_rows()
    for row in rows.values():
        brief = row["sessions"][0]["policy"]["cowork_brief"]
        brief["deliverables"].append(dict(brief["deliverables"][0], key="rider_notice"))
    snapshot = write_snapshot(tmp_path / "aiw-run-synthetic", rows)
    records, task1 = packet_inputs_from_snapshot(snapshot, [A1], COHORT)[A1]
    facts = check_facts(resolved.rubric, 1, resolved.facts[1], facts_overlay(resolved.binding))
    return records, task1, facts


@pytest.mark.parametrize("scenario,expected", [("rd", 27), ("acme", 28)])
def test_answer_without_removed_fields_scores(tmp_path, scenario, expected):
    files = library_files({"des_3", "des_11"})
    rubric, binding = RUBRIC, BINDING
    if scenario == "acme":
        choice = json.loads(files[RUBRIC])["library"]
        files = acme_files()
        rubric, binding = "scenario/acme_ferry-rubric.json", "scenario/acme_ferry-binding.json"
        data = json.loads(files[rubric])
        data.pop("exclude_items", None)
        data["library"] = choice
        files[rubric] = json.dumps(data)
    resolved = compile_unit(files, rubric, binding)
    records, task1, facts = world(tmp_path, resolved)
    package = generate_prompts(resolved.rubric, facts)
    original = unit_fixture.answers

    def answers(_facts):
        rows = {dim: json.loads(value) for dim, value in original(facts).items()}
        rows["delegation"]["del_choices"][0]["id"] = facts["open_choices"][0]["id"]
        rows["diligence"]["dil_general_checks"][0]["basis"] = facts["sources"][0]["id"]
        rows["diligence"]["dil_unshared_removals"] = []
        return {dim: json.dumps({key: value for key, value in row.items()
                                 if key in package.schemas[dim]["properties"]})
                for dim, row in rows.items()}

    with patch.object(unit_fixture, "answers", answers):
        scored, _, _, cards = unit_fixture.score_and_write(resolved, records, task1)
    statuses = {item: status for cell in scored.cells.values()
                for item, status in cell["item_statuses"].items() if item in resolved.rubric.tiers}
    assert len(statuses) == expected
    assert not {"des_3", "des_11"} & statuses.keys()
    assert cards.cards.keys() == scored.cells.keys()
    raw = json.loads(answers(facts)["description"])
    prepared = prepare_session(records, rubric=resolved.rubric, effective=facts,
                               dimension_order=list(scored.cells), task1=task1)
    schema = package.schemas["description"]
    _, errors = validate_v6("description", raw, facts, prepared.context,
                            prompt=compile_prompt(schema, b""), scorer="draft_11")
    assert errors == []
    del raw["des_goal"]
    assert validate_evidence(resolved.rubric, "description", raw, facts,
                             prepared.context)[1] == [dict(field="$", error="schema:required")]


def test_shared_sources_and_checkpoint_focus_follow_selection(tmp_path):
    resolved = library_unit({"del_6", "dis_8", "dis_9", "dis_10"})
    records, task1, facts = world(tmp_path, resolved)
    package = generate_prompts(resolved.rubric, facts)
    original = unit_fixture.answers

    def answers(_facts):
        return {dim: json.dumps({key: value for key, value in json.loads(raw).items()
                                 if key in package.schemas[dim]["properties"]})
                for dim, raw in original(facts).items()}

    with patch.object(unit_fixture, "answers", answers):
        scored, _, _, _ = unit_fixture.score_and_write(resolved, records, task1)
    prepared = prepare_session(records, rubric=resolved.rubric, effective=facts,
                               dimension_order=list(scored.cells), task1=task1)
    for dim in ("delegation", "discernment"):
        projection = project_dimension(dim, scored.cells[dim], rubric=resolved.rubric,
                                       prepared=prepared, facts=facts)
        assert set(projection["card_focus_refs"]) == ({"del_9"} if dim == "delegation" else set())
    assert "del_choices" in package.schemas["delegation"]["properties"]
    assert "dis_issues" not in package.schemas["discernment"]["properties"]


def test_baseline_validator_reuses_file_reads(monkeypatch):
    from aiw_scoring import step_validation_v6

    clear = getattr(step_validation_v6.validator, "cache_clear", None)
    if clear is not None:
        clear()
    reads = []
    original = Path.read_bytes

    def read(path):
        if path.parent == step_validation_v6.BASELINE:
            reads.append(path.name)
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read)
    step_validation_v6.validator("description")
    first = list(reads)
    assert first
    step_validation_v6.validator("description")
    assert reads == first
