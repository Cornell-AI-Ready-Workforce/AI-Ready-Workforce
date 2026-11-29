"""Text hashing, exclusion boundaries, and annotation names from compiled data."""

import json
from copy import deepcopy
from hashlib import sha256

import pytest
from test_engine_draft13 import RUBRIC, case_for, score
from test_engine_overlay_guards import compile_overlay, overlay_tree

from aiw_scoring.engine_cell import projection
from aiw_scoring.engine_saved import differences, encoded
from aiw_scoring.rubric import load_rubric


def sha(text):
    return sha256(text.encode("utf-8")).hexdigest()


def test_free_text_is_hashed_without_unicode_normalization():
    spec = load_rubric(RUBRIC)
    cell = score(spec, "discernment", case_for("discernment"))
    note = "Synthetic café\n"
    cell["cannot_assess"] = [dict(item="dis_13", reason="absent_record", ref="R3", note=note)]
    cell["raw_answer"]["flag"]["reason"] = note
    cell["joined_answer"]["flag"]["reason"] = note
    # Even a flag reason that looks like a closed enum is always text.
    cell["flags"] = {"reason": "yes", "raised": True}
    result = projection(cell, "discernment", spec)
    assert result["cannot_assess"][0]["note"] == {"sha256": sha(note)}
    assert result["flags"]["reason"] == {"sha256": sha("yes")}
    for field in ("raw_answer", "joined_answer"):
        expected = json.dumps(
            cell[field], ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        assert result[field + "_sha256"] == sha(expected)
        assert field not in result
    assert note.encode() not in encoded(result)
    changed = deepcopy(cell)
    changed["cannot_assess"][0]["note"] = "Synthetic cafe\u0301\n"
    other = projection(changed, "discernment", spec)
    assert list(differences(result, other)) == [["cannot_assess", 0, "note", "sha256"]]


def test_record_and_code_fact_text_never_becomes_a_path_or_value():
    spec = load_rubric(RUBRIC)
    cell = score(spec, "diligence", case_for("diligence"))
    key, text = "Synthetic document title é", "Synthetic quoted evidence é"
    cell["code_facts"]["changed_by_ai"][key] = True
    cell["record"]["synthetic_note"] = {"note": text}
    result = projection(cell, "diligence", spec)
    assert result["code_facts"][sha("changed_by_ai")][sha(key)] is True
    assert result["record"][sha("synthetic_note")]["note"] == {"sha256": sha(text)}
    assert b"Synthetic" not in encoded(result)


@pytest.mark.parametrize("field", ["source_run", "source_cell_sha256"])
def test_only_source_receipts_are_excluded_from_cell_projection(field):
    spec = load_rubric(RUBRIC)
    cell = score(spec, "description", case_for("description"))
    before = projection(cell, "description", spec)
    cell[field] = "synthetic_receipt"
    assert projection(cell, "description", spec) == before
    cell["unexpected_receipt"] = "synthetic_receipt"
    with pytest.raises(ValueError, match="^engine_saved_unclassified_cell_field$"):
        projection(cell, "description", spec)


@pytest.mark.parametrize(
    "dimension,field", [("description", "decision_gap"), ("diligence", "no_ai_output")]
)
def test_new_revision_and_annotation_names_select_compared_fields(tmp_path, dimension, field):
    document = overlay_tree(tmp_path)
    document["revision"] = "draft_14"
    document["code_flags"][0]["field"] = "no_ai_output"
    document["gap_flags"][0].update(
        suffixes={"_format": "decision_gap", "_reason": "rationale_gap"}, blocking="decision_gap"
    )
    spec = compile_overlay(tmp_path, document)
    cell = score(spec, dimension, case_for(dimension))
    assert cell["scorer"] == "draft_14"
    assert cell[field] is False
    before = projection(cell, dimension, spec)
    assert before["scorer"] == "draft_14"
    assert before[field] is False
    cell[field] = True
    assert list(differences(before, projection(cell, dimension, spec))) == [[field]]
    cell.pop(field)
    with pytest.raises(ValueError, match="^engine_saved_(code|gap)_flag$"):
        projection(cell, dimension, spec)
