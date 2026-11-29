"""L517: a scenario with no calculation fields renders and scores (S11 Goal 1)."""

import dataclasses
import hashlib
import json

import pytest
from binding_fixture import write_binding
from item21_fixture import before_item_21
from test_engine_facts import cli, inputs, v2
from test_engine_packet import A1, write_snapshot
from test_engine_scenario import ACTIVE, OWN, SECRET, SHEETS, no_calculations, overlay, run
from test_engine_score import COHORT, RUBRIC, Stub, answers, rubric_tree, snapshot_rows

from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.prompts import (
    SLOT_LINE,
    calculation_fields,
    fill_calculation_slot,
    generate_prompts,
)
from aiw_scoring.rubric import SCHEMAS, RubricError, load_rubric
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.scenario_binding import load_binding

NONE = dict(OWN, edit=no_calculations)

# The slot line of each dimension with no calculation fields, must_not_share off and on.
BASE = (
    b"the open choices with ids (open_choices), the things that matter with ids "
    b"(things_that_matter), the requirements with ids (requirements)"
)
UNSHARED = b"the content that must not be shared with ids (must_not_share).\n"
SOURCES = BASE + b" and the sources with ids (sources).\n"
DELEGATION = (
    b"the open choices with ids (open_choices), the principal part of each (principal_part)"
    b" and the options the brief names for it, or null (options_named_by_brief), the things"
    b" that matter with ids (things_that_matter), the requirements with ids (requirements)"
    b" and the sources with ids (sources).\n"
)
LINES = {
    False: dict(
        description=b"the open choices (open_choices), the things that matter "
        b"(things_that_matter), the requirements (requirements), the sources (sources) and the "
        b"choices the person must state (material_gaps), with ids.\n",
        delegation=DELEGATION,
        discernment=SOURCES,
        diligence=SOURCES,
    ),
    True: dict(
        description=BASE + b", the sources with ids (sources), the choices the person must "
        b"state with ids (material_gaps) and " + UNSHARED,
        delegation=DELEGATION,
        discernment=BASE + b", the sources with ids (sources) and " + UNSHARED,
        diligence=BASE + b", the sources with ids (sources) and " + UNSHARED,
    ),
}


def slot_lines(raw):
    return [line for line in raw.splitlines(keepends=True) if line.startswith(SLOT_LINE)]


@pytest.fixture(scope="module")
def spec(tmp_path_factory):
    _, spec, _ = rubric_tree(tmp_path_factory.mktemp("none"), SHEETS, overlay=overlay([]), **NONE)
    return spec


def test_a_binding_without_calculations_has_no_fields(spec):
    assert "calculations" not in spec.specification["facts_bindings"][0]
    assert calculation_fields(spec) == ()


@pytest.mark.parametrize("active", [False, True])
def test_the_slot_line_ends_without_calculation_names(spec, active):
    facts = dict(task=1, must_not_share=ACTIVE if active else [])
    instructions = generate_prompts(spec, facts).instructions
    assert {dim: slot_lines(raw) for dim, raw in instructions.items()} == {
        dim: [SLOT_LINE + line] for dim, line in LINES[active].items()
    }
    for raw in instructions.values():
        assert b"headcount" not in raw and b"cost formula" not in raw and b"room count" not in raw


def test_the_facts_cli_builds_a_scenario_without_calculations(tmp_path):
    sheets = {}
    for task in (1, 2):
        (tmp_path / f"in{task}").mkdir()
        out = tmp_path / f"facts-task{task}.json"
        assert cli().main([*inputs(tmp_path / f"in{task}", v2(task)), "--out", str(out)]) == 0
        sheets[task] = json.loads(out.read_bytes())
    _, spec, _ = rubric_tree(tmp_path / "rubric", sheets, edit=no_calculations)
    assert calculation_fields(spec) == ()
    instructions = generate_prompts(spec, dict(task=1, must_not_share=[])).instructions
    assert {dim: slot_lines(raw) for dim, raw in instructions.items()} == {
        dim: [SLOT_LINE + line] for dim, line in LINES[False].items()
    }


def test_an_empty_calculations_list_is_refused(tmp_path):
    path = write_binding(tmp_path, SHEETS, overlay=overlay([]), calculations=[])
    with pytest.raises(RubricError, match="^binding_schema_invalid$"):
        load_binding(path, root=tmp_path)


def test_rows_with_and_without_calculations_are_refused():
    spec = load_rubric(RUBRIC)
    value = thaw(spec.specification)
    del value["facts_bindings"][1]["calculations"]
    other = dataclasses.replace(spec, specification=value)
    with pytest.raises(RubricError, match="^generation_calculation_fields_mismatch$"):
        generate_prompts(other, dict(task=1, must_not_share=[]))


@pytest.mark.parametrize(
    "body,expected",
    [
        (
            b"the headcount, the cost formula, and, with ids, the sources.\r\n",
            b"the sources, with ids.\r\n",
        ),
        (b"the sources, the headcount and the cost formula.\n", b"the sources.\n"),
        (b"a, b, the headcount and the cost formula.\n", b"a and b.\n"),
    ],
)
def test_no_fields_remove_the_names_and_their_joining_words(body, expected):
    text = b"Before.\n" + SLOT_LINE + body + b"After.\n"
    assert fill_calculation_slot(text, ()) == b"Before.\n" + SLOT_LINE + expected + b"After.\n"


def test_a_scenario_without_calculations_scores_four_levels(tmp_path):
    _, spec, _ = rubric_tree(tmp_path / "rubric", SHEETS, overlay=overlay(SECRET), **NONE)
    snapshot = write_snapshot(tmp_path / "aiw-run-synthetic", snapshot_rows())
    inputs = packet_inputs_from_snapshot(snapshot, [A1], COHORT)
    rows = answers()
    rows["diligence"]["dil_unshared_removals"] = []
    stub = Stub({dim: json.dumps(value) for dim, value in rows.items()})
    result = run(spec, inputs, A1, stub)
    assert len(stub.bodies) == 4
    assert all(result.runs[dim].failure is None for dim in result.runs)
    assert len(result.levels) == 4 and None not in result.levels.values()
    assert all(b"the sources with ids (sources)" in body for body in stub.bodies)
    assert not any(b"room count" in body or b"unit price" in body for body in stub.bodies)


# sha256 of the instructions the S10 code renders for each shipped binding.
# L523 (S13) adds item 21 to Description; BEFORE_ITEM_21 holds its S10 sha.
VENDOR = {
    False: dict(
        delegation="65e9db878cdfdc1e6f25a41888e37cbfd827a88e5465893b8ee178fffff9fd74",
        description="cb718a2435835f76a0c259a42722daee415b39b2f22cbf9f2d5fbf38af3bf2ce",
        diligence="a14b7688720cd5936b025d75a32ff58e89cf833d3ea56721d0b93a9c4cde3c64",
        discernment="5974ed4c8173102155b13e0f7dfc02e62d8e8703dd49d40e6c45d782f85e400f",
    ),
    True: dict(
        delegation="65e9db878cdfdc1e6f25a41888e37cbfd827a88e5465893b8ee178fffff9fd74",
        description="4b5ac7a605f8be8e6f471c6863613269071fb471750704410e7a53cedae0db52",
        diligence="56d3cf91fcae11b2310c1d98c5c69170cc624446ef53acb00a5e3d98ba0d0333",
        discernment="cd833b9b7da397bd9170a3efd97bdd19afceacd63f3137deb9412c8868ead8c4",
    ),
}


BEFORE_ITEM_21 = {
    ("vendor_onboarding_day", False): (
        "5392801e39fdd7f3c638e7c76b317009c15a87728fd375086e288797f4e562d4"
    ),
    ("vendor_onboarding_day", True): (
        "2db05175249fbb421e0cd9cccb0c8e5c19fa70e2b35cd6e6481e0e19b5553a5d"
    ),
}


@pytest.mark.parametrize("active", [False, True])
@pytest.mark.parametrize("name,expected", [("vendor_onboarding_day", VENDOR)])
def test_shipped_bindings_keep_the_s10_prompt_bytes(name, expected, active):
    binding = load_binding(SCHEMAS / f"{name}-binding.json")
    spec = load_rubric(SCHEMAS / "study1-draft13.json", binding=binding)
    facts = dict(task=1, must_not_share=ACTIVE if active else [])
    instructions = generate_prompts(spec, facts).instructions
    digests = {dim: hashlib.sha256(raw).hexdigest() for dim, raw in instructions.items()}
    assert digests == expected[active]
    before = hashlib.sha256(before_item_21(instructions["description"])).hexdigest()
    assert before == BEFORE_ITEM_21[name, active]
