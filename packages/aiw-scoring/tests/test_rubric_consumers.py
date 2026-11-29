"""Accepted controls either execute or refuse unsupported non-default semantics."""

import hashlib
import json

import pytest
from rubric_fixture import inline_document, pin_file, repin, write_document

from aiw_scoring.rubric import RubricError, load_rubric


def _set(document, pointer, value):
    parts = pointer.split("/")
    for part in parts[:-1]:
        document = (
            next(row for row in document if row["id"] == part[1:])
            if part.startswith("@")
            else document[int(part)]
            if isinstance(document, list)
            else document[part]
        )
    key = int(parts[-1]) if isinstance(document, list) else parts[-1]
    document[key] = value


@pytest.mark.parametrize(
    "kind,pointer,value",
    [
        ("rubric", "templates/@prompt/dimension", "description"),
        ("rubric", "facts_bindings/0/calculations/0/to_field", "cost_formula"),
        ("rubric", "items/@des_1/reduce", {"kind": "copy"}),
        ("rubric", "records/@flag/reduce", {"kind": "nonempty"}),
        ("rubric", "records/@flag/fields", ["unused_flag"]),
        ("rubric", "records/@des_12/fields", ["des_12", "unused_count"]),
        ("rubric", "records/@flag/dimension", "description"),
        ("rubric", "records/@flag/activation", "must_not_share"),
        ("rubric", "records/@cannot_assess_items/dimension", "discernment"),
        ("rubric", "records/@cannot_assess_items/activation", "must_not_share"),
        ("rubric", "records/@delegation_corrections/source", "certainty"),
        ("rubric", "records/@protected_records/source", "corrections"),
        ("rubric", "calibration/stages/0/method", "strict_session_majority"),
        ("rubric", "calibration/stages/0/pending", ["des_1"]),
        ("rubric", "calibration/stages/2/source", "draft_9"),
        ("rubric", "calibration/initial_tiers/des_1/tier", "hard"),
        ("rubric", "calibration/initial_tiers/des_20/tier", "easy"),
        ("policies", "item_profiles/instruction_standard_inherit/filters", ["person"]),
        (
            "policies",
            "evidence/edit_effect_order",
            ["improves", "unreadable", "adds_error", "not_applicable"],
        ),
        ("policies", "filters/final_read/aggregation", "any_target"),
        ("policies", "filters/final_read/fallback", "all_known_files"),
        ("policies", "filters/after_protected/before_submission", True),
        ("policies", "filters/ai_then_person/rule", "issue_closure"),
        (
            "policies",
            "source_profiles/pairs_none_ai_then_person/filters",
            ["ai_then_person", "person"],
        ),
        ("policies", "source_profiles/act_ids_none_person/citations", []),
        ("policies", "source_profiles/markers_none_judge/unique", False),
        ("policies", "source_profiles/act_ids_none_person/unique", True),
        (
            "policies",
            "source_profiles/named_checks_check_items_person_named_check_chain/unique",
            True,
        ),
        (
            "policies",
            "source_profiles/removals_must_not_share_person_after_protected/filters",
            ["person"],
        ),
        ("policies", "source_profiles/code_none_final_read/filters", []),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_unsupported_controls_refuse_at_load(tmp_path, kind, pointer, value):
    document = inline_document()
    if kind == "rubric":
        _set(document, pointer, value)
        path = write_document(tmp_path, document)
    else:
        path = write_document(tmp_path, document)
        document = json.loads(path.read_bytes())
        pin = next(row["pin"] for row in document["templates"] if row["kind"] == "policies")
        policies = json.loads((tmp_path / pin["file"]).read_bytes())
        _set(policies, pointer, value)
        repin(tmp_path, pin, json.dumps(policies, separators=(",", ":")).encode())
        path.write_text(json.dumps(document, separators=(",", ":")))
    with pytest.raises(RubricError, match="^unsupported_contract_value:"):
        load_rubric(path, root=tmp_path)


def test_verified_historical_tiers_are_immutable_and_do_not_reopen_root(tmp_path):
    document = inline_document()
    pin = document["migrations"]["historical_tiers"]
    table = json.loads(pin_file(pin["file"]).read_bytes())
    table["des_1"]["tier"] = "hard"
    document["calibration"]["initial_tiers"]["des_1"]["tier"] = "hard"
    body = (json.dumps(table, indent=2) + "\n").encode()
    target = tmp_path / pin["file"]
    target.parent.mkdir(parents=True)
    target.write_bytes(body)
    pin["sha256"] = hashlib.sha256(body).hexdigest()
    spec = load_rubric(write_document(tmp_path, document), root=tmp_path)
    assert spec.historical_tiers["des_1"]["tier"] == "hard"
    with pytest.raises(TypeError):
        spec.historical_tiers["des_1"]["tier"] = "easy"
    target.write_bytes(b"{}")
    assert spec.historical_tiers["des_1"]["tier"] == "hard"
