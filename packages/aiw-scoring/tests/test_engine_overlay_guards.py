"""Overlay compiler and derive regressions from gate r10, using synthetic inputs."""

import json
from copy import deepcopy

import pytest
from evidence_corpus import MISSING, finish
from rubric_fixture import copy_references, inline_document, repin
from test_engine_draft13 import RUBRIC, case_for, score

from aiw_scoring.rubric import RubricError, load_rubric
from aiw_scoring.scoring import derive_score


def overlay_tree(root):
    document = json.loads(RUBRIC.read_bytes())
    copy_references(document, root)
    base = json.loads((root / document["base"]["file"]).read_bytes())
    copy_references(base, root)
    copy_references(inline_document(), root)
    return document


def compile_overlay(root, document):
    path = root / "overlay.json"
    path.write_text(json.dumps(document))
    return load_rubric(path, root=root)


@pytest.mark.parametrize(
    "case,error",
    [
        ("nested", "derivation_base_version"),
        ("scenario", "derivation_scenario_mismatch"),
        ("source_missing", "derivation_source"),
        ("source_dimension", "derivation_source"),
        ("source_kind", "derivation_source_kind"),
        ("exclusion_wire", "derivation_exclusion_kind"),
        ("removed_unknown", "derivation_removed_gate"),
        ("flag_duplicate", "derivation_duplicate_id"),
        ("tier_inventory", "derivation_tier_inventory"),
        ("tier_invalid", "draft11_tier_invalid: dil_9"),
    ],
)
def test_overlay_compile_refusals(tmp_path, case, error):
    document = overlay_tree(tmp_path)
    if case == "nested":
        repin(tmp_path, document["base"], json.dumps(document).encode())
    elif case == "scenario":
        document["scenario_id"] = "different_scenario"
    elif case.startswith("source_"):
        document["items"][0]["source"] = {
            "source_missing": "unknown_source",
            "source_dimension": "del_choices",
            "source_kind": "dis_issues",
        }[case]
    elif case == "exclusion_wire":
        document["items"][0]["exclude_source"] = "dis_questions_claim"
    elif case == "removed_unknown":
        document["remove_gates"].append("dis_999")
    elif case == "flag_duplicate":
        document["code_flags"].append(deepcopy(document["code_flags"][0]))
    else:
        tiers = json.loads((tmp_path / document["tiers"]["file"]).read_bytes())
        if case == "tier_inventory":
            tiers.pop("del_10")
        else:
            tiers["dil_9"]["guess"] = 0
        repin(tmp_path, document["tiers"], json.dumps(tiers).encode())
    with pytest.raises(ValueError, match="^" + error + "$"):
        compile_overlay(tmp_path, document)


def test_overlay_cannot_remove_leak_cap(tmp_path):
    document = overlay_tree(tmp_path)
    document["remove_gates"].append("dil_5")
    with pytest.raises(RubricError, match="^derivation_removed_gate$"):
        compile_overlay(tmp_path, document)


@pytest.mark.parametrize("field,kind", [
    # Both paths share the reserved-field set. Keep consequential scoring fields,
    # each other set source, and the independent gap collision check.
    *((field, "code") for field in
      ("level", "leak", "score", "closed_items", "raw_answer_sha256", "source_run")),
    ("level", "gap"),
])
def test_overlay_output_names_cannot_shadow_cell_fields(tmp_path, field, kind):
    document = overlay_tree(tmp_path)
    if kind == "code":
        document["code_flags"][0]["field"] = field
    else:
        document["gap_flags"][0].update(
            suffixes={"_format": field, "_reason": "reason_gap"}, blocking=field
        )
    with pytest.raises(RubricError, match="^derivation_output_collision$"):
        compile_overlay(tmp_path, document)


def test_hand_fix_does_not_copy_standing_fault_marker():
    spec = load_rubric(RUBRIC)
    case = case_for("discernment")
    case["packet"]["final"][0]["body"] = MISSING
    result = score(spec, "discernment", case)
    assert result["item_statuses"]["dis_13"] == "cannot_assess"
    assert not any(row["item"] == "dis_13" for row in result["cannot_assess"])


def test_mixed_changed_by_ai_map_has_ai_file():
    spec = load_rubric(RUBRIC)
    case = case_for("diligence")
    case["packet"]["trace"] = [e for e in case["packet"]["trace"] if e["id"] != "R2"]
    result = score(spec, "diligence", case)
    assert result["code_facts"]["changed_by_ai"] == {"Flyer": True, "Form": False}
    assert result["no_ai_file"] is False


@pytest.mark.parametrize("value", [0, 1, "false", None])
def test_non_boolean_code_facts_refuse(value):
    spec = load_rubric(RUBRIC)
    case = finish(case_for("diligence"), "nonbool", (), False)
    case["context"]["code_facts"]["changed_by_ai"]["Flyer"] = value
    with pytest.raises(ValueError, match="^draft13_code_facts_invalid$"):
        derive_score(
            spec, "diligence", case["answers"]["diligence"], case["facts"], case["context"]
        )


@pytest.mark.parametrize("dimension", ["delegation", "discernment", "diligence"])
def test_unknown_gap_kind_refuses_other_dimensions(dimension):
    case = case_for(dimension)
    case["facts"]["material_gaps"] = ["unknown_suffix"]
    with pytest.raises(ValueError, match="^unknown_gap_kind$"):
        score(load_rubric(RUBRIC), dimension, case)


@pytest.mark.parametrize(
    "section,index,field,value",
    [
        ("items", 0, "unknown_policy", "missing_final_then_pass_then_whole_unknown"),
        ("items", 1, "unknown_policy", "inherit"),
        ("code_flags", 0, "reduce", "none_true"),
    ],
)
def test_removed_dead_fields_are_not_accepted(tmp_path, section, index, field, value):
    document = overlay_tree(tmp_path)
    document[section][index][field] = value
    with pytest.raises(RubricError, match="schema"):
        compile_overlay(tmp_path, document)
