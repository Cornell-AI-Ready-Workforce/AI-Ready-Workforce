"""Prompt-byte and schema contracts use synthetic inputs and repinned copies.

The legacy assembler and frozen snapshot supply independent expected outputs.
Recipe mutations exercise generation, not per-field legacy scoring admission.
"""

import json
from copy import deepcopy

import pytest
from rubric_fixture import copy_references, inline_document, repin, write_document

from aiw_scoring.prompts import facts_bytes, generate_prompts
from aiw_scoring.rubric import RubricError, load_rubric
from aiw_scoring.step_prompts_v6 import study1_facts


def generation_reference(document):
    return next(row["pin"] for row in document["templates"] if row["kind"] == "generation")


@pytest.mark.parametrize("task", [1, 2])
@pytest.mark.parametrize("explicit", [False, True])
def test_facts_bytes_match_legacy_overlay_and_serialization(task, explicit):
    facts = dict(task=task, title="synthetic café", tokens="{{FACTS_SHEET}} {{PACKET}}")
    if explicit:
        facts.update(study1_facts(dict(task=task)))
    original = deepcopy(facts)
    expected = (json.dumps(study1_facts(facts), ensure_ascii=False, indent=1) + "\n").encode()
    assert facts_bytes(load_rubric(), facts) == expected
    assert facts == original


@pytest.mark.parametrize("task", [1, 2])
@pytest.mark.parametrize("field", ["material_gaps", "must_not_share", "person_only_steps"])
def test_facts_bytes_refuse_packet_overlay_mismatch(task, field):
    facts = study1_facts(dict(task=task))
    facts[field] = ["synthetic_mismatch"]
    with pytest.raises(RubricError, match="^packet_facts_mismatch$"):
        facts_bytes(load_rubric(), facts)


def test_facts_overlay_pin_is_rechecked_after_compilation(tmp_path):
    document = inline_document()
    spec = load_rubric(write_document(tmp_path, document), root=tmp_path)
    reference = document["facts_bindings"][0]["overlay"]
    path = tmp_path / reference["file"]
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(RubricError, match="^reference_hash_mismatch:"):
        facts_bytes(spec, dict(task=1), root=tmp_path)


@pytest.mark.parametrize("active", [False, True])
def test_conditional_schema_and_prompt_follow_source_activation(active):
    package = generate_prompts(
        load_rubric(), {"must_not_share": [dict(id="synthetic")] if active else []}
    )
    schema = package.schemas["diligence"]
    assert ("dil_unshared_removals" in schema["properties"]) is active
    assert ("dil_unshared_removals" in schema["required"]) is active
    enum = schema["properties"]["cannot_assess_items"]["items"]["properties"]["item"]["enum"]
    assert ("dil_4" in enum) is active
    assert (b"dil_unshared_removals" in package.instructions["diligence"]) is active


@pytest.mark.parametrize(
    "mutation,error",
    [
        ("unknown", "schema"),
        ("range", "generation_range_invalid"),
        ("missing_dimension", "generation_dimensions_mismatch"),
        ("missing_prose", "generation_reference_missing"),
        ("missing_schema_field", "generation_source_inventory"),
    ],
)
def test_generation_recipe_refuses_invalid_structure(tmp_path, mutation, error):
    document = inline_document()
    copy_references(document, tmp_path)
    reference = generation_reference(document)
    plan = json.loads((tmp_path / reference["file"]).read_bytes())
    if mutation == "unknown":
        plan["unexpected"] = True
    elif mutation == "range":
        plan["dimensions"][0]["sections"][0]["range"] = [0, 10**9]
    elif mutation == "missing_dimension":
        plan["dimensions"].pop()
    elif mutation == "missing_prose":
        plan["dimensions"][0]["sections"][0]["prose"] = "missing"
    else:
        plan["schema_sections"] = []
    repin(tmp_path, reference, json.dumps(plan, separators=(",", ":")).encode())
    with pytest.raises(RubricError, match=f"^{error}(?::|$)"):
        generate_prompts(
            load_rubric(write_document(tmp_path, document), root=tmp_path),
            {"must_not_share": [dict(id="synthetic")]},
        )
