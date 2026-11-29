"""Scenario bindings (S8, O4): load checks, the Study 1 binding, retier and the L494 order."""

import dataclasses
import json
import traceback
from copy import deepcopy

import pytest
from binding_fixture import STUDY1_BINDING, write_binding
from draft7_fixture import named
from rubric_fixture import copy_references, inline_document, pin_file, repin
from test_engine_draft13 import case_for, score
from test_engine_request import facts_for
from test_engine_score import RUBRIC, rubric_tree

from aiw_scoring import tiers
from aiw_scoring.engine_score import session_dimension_order
from aiw_scoring.rubric import RubricError, load_rubric
from aiw_scoring.rubric_derivation import thaw
from aiw_scoring.scenario_binding import load_binding, load_package_binding

SHEETS = [f"rating/facts-sheet-v1-task{task}.json" for task in (1, 2)]
STUDY1_PATH = "src/aiw_research/schemas/rubrics/study1-binding.json"


def plain(spec):
    return json.dumps(thaw(spec.specification))


RUBRIC_EXCLUDE = '"exclude": ["inputs", "brief", "request_email", "other_deliverable", "none"]'


def test_the_study1_binding_gives_the_unbound_rubric():
    unbound = load_rubric(RUBRIC)
    bound = load_rubric(RUBRIC, binding=load_binding(STUDY1_BINDING))
    # F1: the binding list replaces the rubric dil_9 list (the item row and its derivation
    # row). The other rubric entries are not Study 1 source ids, so no basis changes.
    assert plain(unbound).count(RUBRIC_EXCLUDE) == 2
    assert plain(bound) == plain(unbound).replace(RUBRIC_EXCLUDE, '"exclude": ["request_email"]')
    assert (bound.sha256, thaw(bound.receipts)) == (unbound.sha256, thaw(unbound.receipts))
    assert thaw(bound.tiers) == thaw(unbound.tiers)
    assert plain(bound.base) == plain(unbound.base)
    assert unbound.binding is None and bound.binding.specification["scenario_id"] == "study1"


def test_the_package_binding_equals_the_repository_binding():
    pins = {sheet: pin_file(sheet).read_bytes() for sheet in SHEETS}
    packaged = load_package_binding(STUDY1_PATH, outside_pins=pins)
    assert packaged == load_binding(STUDY1_BINDING)


@pytest.mark.parametrize(
    "change,code",
    [
        ("missing", f"outside_pin_missing: {SHEETS[1]}"),
        ("extra", "outside_pin_extra: rating/extra.json"),
        ("changed", f"reference_hash_mismatch: {SHEETS[0]}"),
    ],
)
def test_a_package_binding_refuses_a_wrong_outside_pin_mapping(change, code):
    pins = {sheet: pin_file(sheet).read_bytes() for sheet in SHEETS}
    if change == "missing":
        del pins[SHEETS[1]]
    elif change == "extra":
        pins["rating/extra.json"] = b"{}"
    else:
        pins[SHEETS[0]] += b"\n"
    with pytest.raises(RubricError, match=f"^{code}$"):
        load_package_binding(STUDY1_PATH, outside_pins=pins)


def sheets(**changes):
    return {task: dict(facts_for(task), **changes) for task in (1, 2)}


def tasks(document):
    document["facts"][1]["task"] = 1


def effective(document):
    document["facts"][0]["effective_sha256"] = "0" * 64


def tier_sha(document):
    document["tier_source"]["sha256"] = "0" * 64


SECRET = "Private synthetic value 7731"
BINDING_REFUSALS = [
    (dict(edit=tasks), "binding_facts_tasks"),
    (dict(sheets={1: facts_for(2), 2: facts_for(2)}), "facts_task_mismatch"),
    (dict(edit=effective), "effective_facts_hash_mismatch"),
    (dict(sheets=sheets(sources=["src"])), "binding_facts_sources_invalid"),
    (dict(source_exclusions=["memo"]), "binding_source_exclusion_unknown"),
    (dict(source_exclusions=["request_email"]), "binding_source_exclusion_unknown"),
    (dict(rubric_revision="draft_12"), "binding_revision_mismatch"),
    (dict(edit=tier_sha), "binding_tier_source_mismatch"),
    (
        dict(tier_source=dict(scenario_id="other", revision="draft_13", sha256="0" * 64)),
        "binding_tier_source_mismatch",
    ),
    (dict(gap_kinds={"_format": "choice_gap"}), "binding_gap_kinds_mismatch"),
    (
        dict(gap_kinds={"_a": "choice_gap", "_b": "reason_gap", "_c": "x"}),
        "binding_gap_kinds_mismatch",
    ),
    (dict(scenario_id=SECRET), "binding_schema_invalid"),
]


@pytest.mark.parametrize("change,code", BINDING_REFUSALS)
def test_binding_refusals_use_fixed_codes(tmp_path, change, code):
    change = dict(change)
    facts = change.pop("sheets", None)
    with pytest.raises(RubricError) as raised:
        rubric_tree(tmp_path, facts, **change)
    assert raised.value.args[0] == code
    assert SECRET not in str(raised.value)


NAME = "private_synthetic_7731"


def duplicate_key(root, path):
    raw = path.read_text()
    path.write_text(raw.replace("{", f'{{"{NAME}": 1, "{NAME}": 2, ', 1))


def duplicate_sheet_key(root, path):
    document = json.loads(path.read_text())
    body = f'{{"task": 1, "{NAME}": 1, "{NAME}": 2}}'.encode()
    repin(root, document["facts"][0]["approved"], body)
    path.write_text(json.dumps(document))


def no_task2_overlay(root, path):
    document = json.loads(path.read_text())
    fields = json.loads((root / document["overlay"]["file"]).read_bytes())
    repin(root, document["overlay"], json.dumps({"1": fields["1"]}).encode())
    path.write_text(json.dumps(document))


def no_gap_kinds(root, path):
    document = json.loads(path.read_text())
    del document["gap_kinds"]
    path.write_text(json.dumps(document))


def calculation(from_field, to_field):
    return dict(calculations=[dict(from_field=from_field, to_field=to_field, operation="copy")])


# F3: each refusal is a fixed code; none repeats a supplied key or field name.
ECHO_REFUSALS = [
    ({NAME: 1}, None, "binding_schema_invalid"),
    ({}, no_gap_kinds, "binding_schema_invalid"),
    ({}, duplicate_key, "binding_json_invalid"),
    ({}, duplicate_sheet_key, "binding_pin_json_invalid"),
    ({}, no_task2_overlay, "binding_overlay_task_missing"),
    (calculation(NAME, NAME), None, "binding_calculation_field_missing"),
    (calculation("headcount", NAME), None, "binding_calculation_field_invalid"),
]


@pytest.mark.parametrize("changes,edit,code", ECHO_REFUSALS)
def test_binding_refusals_never_repeat_the_input(tmp_path, changes, edit, code):
    path = write_binding(tmp_path, sheets(), source_exclusions=[], **changes)
    if edit is not None:
        edit(tmp_path, path)
    with pytest.raises(RubricError) as raised:
        load_binding(path, root=tmp_path)
    assert raised.value.args == (code,)
    # A printed traceback hides the parser and schema messages too.
    assert NAME not in "".join(traceback.format_exception(raised.value))


def test_a_large_binding_file_is_refused(tmp_path):
    path = write_binding(tmp_path, sheets(), source_exclusions=[])
    path.write_text(path.read_text() + " " * 20_000)
    with pytest.raises(RubricError, match="^binding_file_too_large$"):
        load_binding(path, root=tmp_path)


def test_a_schema_version_1_rubric_refuses_a_binding(tmp_path):
    document = json.loads(RUBRIC.read_bytes())
    copy_references(document, tmp_path)
    base = json.loads((tmp_path / document["base"]["file"]).read_bytes())
    copy_references(base, tmp_path)
    copy_references(inline_document(), tmp_path)
    binding = load_binding(write_binding(tmp_path, sheets(), source_exclusions=[]), root=tmp_path)
    path = tmp_path / document["base"]["file"]
    with pytest.raises(RubricError, match="^binding_requires_derivation$"):
        load_rubric(path, root=tmp_path, binding=binding)


def dil_9(spec, case):
    items = score(spec, "diligence", deepcopy(case))["items"]
    return next(item for item in items if item["id"] == "dil_9")["status"]


def test_a_binding_source_exclusion_removes_that_basis_from_dil_9(tmp_path):
    _, own, _ = rubric_tree(tmp_path, source_exclusions=["src"])
    rule = next(row for row in own.specification["derivation"]["items"] if row["id"] == "dil_9")
    assert list(rule["exclude"]) == ["src"]
    case = case_for("diligence", 4)
    row = named(act="M4", reported="A2", closed="M5")
    row["basis"] = "src"
    case["answers"]["diligence"]["dil_named_checks"] = [row]
    assert (dil_9(own, case), dil_9(load_rubric(RUBRIC), case)) == ("no", "yes")


def test_only_the_binding_excludes_request_email_from_dil_9(tmp_path):
    _, own, _ = rubric_tree(tmp_path, source_exclusions=[])
    study1 = load_rubric(RUBRIC, binding=load_binding(STUDY1_BINDING))
    case = case_for("diligence", 4)
    source = dict(id="request_email", title="Synthetic email", holds="Synthetic holding")
    case["facts"]["sources"].append(source)
    row = named(act="M4", reported="A2", closed="M5")
    row["basis"] = "request_email"
    case["answers"]["diligence"]["dil_named_checks"] = [row]
    # F1: an empty binding list counts it; Study 1 (bound or unbound) still excludes it.
    statuses = [dil_9(spec, case) for spec in (own, study1, load_rubric(RUBRIC))]
    assert statuses == ["yes", "no", "no"]


def test_retier_allows_only_the_revision_the_binding_names(tmp_path):
    _, spec, _ = rubric_tree(tmp_path)
    unbound = load_rubric(RUBRIC)
    rows = thaw(spec.tiers)
    current = score(spec, "diligence", case_for("diligence", 4))
    assert current["scorer"] == "draft_13"
    assert tiers.retier(spec, current, rows) == tiers.retier(unbound, current, rows)
    with pytest.raises(ValueError, match="^tiers_cell_scorer_mismatch$"):
        tiers.retier(spec, dict(current, scorer="draft_12"), rows)
    named = dict(thaw(spec.binding.specification), rubric_revision="draft_12")
    other = dataclasses.replace(
        spec, binding=dataclasses.replace(spec.binding, specification=named)
    )
    with pytest.raises(ValueError, match="^tiers_cell_scorer_mismatch$"):
        tiers.retier(other, current, rows)


@pytest.mark.parametrize("value", ["", None, 7])
def test_the_session_order_refuses_an_invalid_id(value):
    with pytest.raises(ValueError, match="^engine_score_session_id_invalid$"):
        session_dimension_order(value)
