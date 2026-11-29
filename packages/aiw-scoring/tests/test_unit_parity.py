"""Recovery Day parity (L537): the unit built from package bytes scores as the package binding."""

import pytest
from test_engine_packet import A1, A2, write_snapshot
from test_engine_score import COHORT, LEVELS, snapshot_rows
from test_version_pins import PINS
from unit_fixture import (
    BINDING,
    ENGINE_RUBRIC,
    RUBRIC,
    package_binding,
    recovery_day_files,
    score_and_write,
)

from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.unit import compile_unit
from aiw_scoring.version_pins import unit_pins, version_pins


@pytest.fixture(scope="module")
def paths():
    """(the package registry path, the unit path) for the Recovery Day binding."""
    return package_binding(), compile_unit(recovery_day_files(), RUBRIC, BINDING)


@pytest.fixture(scope="module")
def inputs(tmp_path_factory):
    root = tmp_path_factory.mktemp("unit-parity")
    snapshot = write_snapshot(root / "aiw-run-synthetic", snapshot_rows())
    return packet_inputs_from_snapshot(snapshot, [A1, A2], COHORT)


def test_the_unit_pins_equal_version_pins(paths):
    package, unit = paths
    assert unit_pins(unit) == version_pins() == unit_pins(package) == PINS


def test_the_unit_compiles_the_package_rubric_binding_and_facts(paths):
    package, unit = paths
    assert unit.rubric is not package.rubric
    # Every compiled field: specification, policies, prose, templates, tiers, receipts,
    # historical tiers, sha256, the compiled base and the bound binding.
    assert unit.rubric == package.rubric
    assert unit.binding == package.binding
    for name in ("binding_id", "scenario_id", "binding_sha256", "facts_sha256"):
        assert getattr(unit, name) == getattr(package, name)
    assert dict(unit.facts) == dict(package.facts) and sorted(unit.facts) == [1, 2]


@pytest.mark.parametrize("task", [1, 2])
def test_the_prompt_bytes_of_each_task_are_equal(paths, task):
    prompts = [
        generate_prompts(
            resolved.rubric,
            check_facts(
                resolved.rubric, task, resolved.facts[task], facts_overlay(resolved.binding)
            ),
        )
        for resolved in paths
    ]
    package, unit = prompts
    assert unit.template == package.template
    assert unit.instructions == package.instructions and len(unit.instructions) == 4
    assert unit.schemas == package.schemas


def test_a_unit_that_names_the_engine_rubric_by_path_has_the_same_pins():
    files = recovery_day_files()
    del files[RUBRIC]
    assert unit_pins(compile_unit(files, ENGINE_RUBRIC, BINDING)) == PINS


@pytest.mark.parametrize("sid", [A1, A2])
def test_a_synthetic_session_scores_and_writes_the_same_on_both_paths(paths, inputs, sid):
    records, task1 = inputs[sid]
    package, unit = (score_and_write(resolved, records, task1) for resolved in paths)
    scored, entry, bodies, payload = package
    assert {dim: level["level"] for dim, level in scored.levels.items()} == LEVELS
    assert None not in scored.cells.values() and len(bodies) == 4
    assert unit[0].cells == scored.cells
    assert unit[0].levels == scored.levels
    assert unit[0].tier_source == scored.tier_source
    # The entry holds the dimension records; entry_sha256 covers all of it.
    assert unit[1] == entry and unit[1]["entry_sha256"] == entry["entry_sha256"]
    # The card inputs: each request body without its random nonce.
    assert unit[2] == bodies
    assert unit[3] == payload
