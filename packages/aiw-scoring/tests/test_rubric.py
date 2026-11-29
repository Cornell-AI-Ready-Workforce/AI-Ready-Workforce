"""Contract-boundary tests for inert rubric loading and legacy inventory parity."""

import hashlib
import json

import pytest
from rubric_fixture import copy_references, inline_document, pin_file, repin, write_document

from aiw_scoring.rubric import DEFAULT_RUBRIC, RubricError, load_rubric


@pytest.fixture
def document():
    return inline_document()


@pytest.mark.parametrize(
    "raw,error", [("{", "^invalid_json:"), ('"rubric"', "^schema:"), ("[]", "^schema:")]
)
def test_malformed_json_fails_before_references_are_opened(tmp_path, raw, error):
    path = tmp_path / "rubric.json"
    path.write_text(raw)
    with pytest.raises(RubricError, match=error):
        load_rubric(path, root=tmp_path)


@pytest.mark.parametrize(
    "location",
    [
        (),
        ("items", 0),
        ("sources", "des_writes"),
        ("gates", 0, "effect"),
        ("facts_bindings", 0, "approved"),
        ("calibration", "stages", 0),
        ("level_rule", "floor"),
        ("reliability", "panel"),
        ("migrations",),
    ],
)
def test_unknown_properties_are_rejected_at_nested_boundaries(tmp_path, document, location):
    target = document
    for key in location:
        target = target[key]
    target["python"] = "eval"
    with pytest.raises(RubricError, match="schema"):
        load_rubric(write_document(tmp_path, document), root=tmp_path)


def test_calibration_removal_refuses_a_share(tmp_path, document):
    document["calibration"]["removal"]["share"] = 0.5
    with pytest.raises(RubricError, match=r"^schema: .*calibration\.removal.*share"):
        load_rubric(write_document(tmp_path, document), root=tmp_path)


@pytest.mark.parametrize(
    "case,error",
    [
        ("missing_top", "schema"),
        ("bad_enum", "schema"),
        ("source", "unresolved_reference"),
        ("profile", "unresolved_reference"),
        ("prose", "unresolved_reference"),
        ("file", "unresolved_file"),
        ("block", "unresolved_block"),
        ("hash", "reference_hash_mismatch"),
        ("cycle", "reference_cycle"),
        ("self_cycle", "reference_cycle"),
        ("duplicate_item", "duplicate_id"),
        ("duplicate_gate", "duplicate_id"),
        ("duplicate_step", "duplicate_id"),
        ("duplicate_record", "duplicate_id"),
        ("retired_item", "retired_id"),
        ("retired_source", "retired_id"),
        ("retired_dependency", "retired_id"),
        ("retired_calibration", "retired_id"),
        ("cross_dimension", "source_dimension"),
        ("graded_points", "graded_points"),
        ("missing_field", "required_judge_sources"),
        ("inactive_source", "inactive_source"),
        ("tier_extra", "tier_inventory"),
        ("traversal", "unsafe_reference"),
        ("forbidden", "unsafe_reference"),
    ],
)
def test_invalid_contracts_fail_closed(tmp_path, document, case, error):
    item = document["items"][0]
    graded = next(i for i in document["items"] if i["kind"] == "graded")
    if case == "missing_top":
        del document["reliability"]
    elif case == "bad_enum":
        item["kind"] = "python"
    elif case == "source":
        item["source"] = "missing"
    elif case == "profile":
        item["policy"] = "missing"
    elif case == "prose":
        item["prose"] = "missing"
    elif case in ("file", "traversal", "forbidden"):
        document["prose"]["description"]["file"] = {
            "file": "src/aiw_research/schemas/steps_v6/absent.txt",
            "traversal": "src/aiw_research/schemas/steps_v6/../../../../escape.txt",
            "forbidden": "src/aiw_research/schemas/steps_v6/locked/secret.txt",
        }[case]
    elif case == "block":
        document["prose"]["description"]["block"] = "P999"
    elif case == "hash":
        document["prose"]["description"]["sha256"] = "0" * 64
    elif case in ("cycle", "self_cycle"):
        document["sources"]["des_writes"]["depends_on"] = [
            "des_writes" if case == "self_cycle" else "des_goal"
        ]
        if case == "cycle":
            document["sources"]["des_goal"]["depends_on"] = ["des_writes"]
    elif case.startswith("duplicate_"):
        target = {
            "duplicate_item": document["items"],
            "duplicate_gate": document["gates"],
            "duplicate_step": graded["reduce"]["steps"],
            "duplicate_record": document["records"],
        }[case]
        target.append(target[0])
    elif case == "retired_item":
        item["id"] = "des_17"
    elif case in ("retired_source", "retired_dependency"):
        document["sources"]["des_17"] = document["sources"].pop("des_writes")
        item["source"] = "des_17"
        if case == "retired_dependency":
            document["sources"]["des_goal"]["depends_on"] = ["des_17"]
    elif case == "retired_calibration":
        document["calibration"]["tier_ids"].append("des_17")
    elif case == "cross_dimension":
        item["source"] = "del_choices"
    elif case == "graded_points":
        graded["reduce"]["points_possible"] = 4
    elif case == "missing_field":
        del document["sources"]["certainty"]
        document["records"] = [r for r in document["records"] if r["source"] != "certainty"]
    elif case == "inactive_source":
        next(i for i in document["items"] if i["id"] == "dil_2")["source"] = "dil_unshared_removals"
    elif case == "tier_extra":
        document["calibration"]["tier_ids"].append("dis_8_10")
    with pytest.raises(RubricError, match=error):
        load_rubric(write_document(tmp_path, document), root=tmp_path)


@pytest.fixture
def reference_tree(tmp_path, document):
    """Copy only explicit non-participant pins; no directory traversal or real cells."""

    copy_references(document, tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    "case", ["frozen", "current", "changed_byte", "unlisted_path", "unknown_hash"]
)
def test_derived_rubric_authenticates_the_description_pin(tmp_path, case):
    rubric = DEFAULT_RUBRIC.with_name("study1-draft13.json")
    data = json.loads(rubric.read_bytes())
    base = json.loads(pin_file(data["base"]["file"]).read_bytes())
    copy_references(data, tmp_path)
    copy_references(base, tmp_path)
    pin = data["description_contract"]["derive"]
    path = tmp_path / pin["file"]
    raw = path.read_bytes()
    current_sha = hashlib.sha256(raw).hexdigest()
    if case == "current":
        pin["sha256"] = current_sha
    elif case == "changed_byte":
        path.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
    elif case == "unlisted_path":
        alternative = path.with_name("unlisted.derive.txt")
        alternative.write_bytes(raw)
        pin["file"] = alternative.relative_to(tmp_path).as_posix()
    elif case == "unknown_hash":
        pin["sha256"] = "0" * 64
    target = tmp_path / rubric.name
    target.write_text(json.dumps(data))

    if case in ("frozen", "current"):
        compiled = load_rubric(target, root=tmp_path)
        assert compiled.receipts[f"{pin['file']}#document"] == pin["sha256"]
        if case == "frozen":
            assert pin["sha256"] != current_sha
    else:
        with pytest.raises(RubricError, match="^reference_hash_mismatch:") as exc:
            load_rubric(target, root=tmp_path)
        assert exc.value.location == pin["file"]


@pytest.mark.parametrize(
    "key,value,code",
    [
        ("stage", "A", "final_stage"),
        ("tier_sha256", "0" * 64, "tier_provenance"),
        ("stage_a_sha256", "0" * 64, "stage_a_provenance"),
        ("goal_rule", {}, "goal_provenance"),
        ("runs", [], "calibration_runs"),
    ],
)
def test_calibration_rejects_inconsistent_provenance(reference_tree, document, key, value, code):
    pin = document["calibration"]["provenance"]
    provenance = json.loads((reference_tree / pin["file"]).read_bytes())
    provenance[key] = value
    repin(reference_tree, pin, json.dumps(provenance).encode())
    target = write_document(reference_tree, document)
    with pytest.raises(RubricError, match=f"^contract_mismatch: {code}$"):
        load_rubric(target, root=reference_tree)


@pytest.mark.parametrize(
    "case",
    [
        "unknown_property",
        "unknown_actor",
        "unknown_filter",
        "retired_prose",
        "changed_bytes",
        "symlink",
    ],
)
def test_dependency_contracts_are_authenticated_and_validated(reference_tree, document, case):
    root = reference_tree
    reference = document["templates"][0]["pin"]
    if case in ("unknown_property", "unknown_actor", "unknown_filter"):
        policy = json.loads((root / reference["file"]).read_bytes())
        if case == "unknown_property":
            policy["unknown_policies"]["standard"]["callable"] = "eval"
        elif case == "unknown_actor":
            policy["filters"]["person"]["allow"] = ["anyone"]
        else:
            policy["source_profiles"][document["sources"]["des_writes"]["profile"]]["filters"] = [
                "missing"
            ]
        repin(root, reference, json.dumps(policy).encode())
        expected = "schema|unresolved_reference"
    else:
        reference = document["prose"]["description"]
        path = root / reference["file"]
        if case == "retired_prose":
            repin(root, reference, path.read_bytes() + b"\ndes_17\n")
            expected = "retired_id"
        elif case == "changed_bytes":
            path.write_bytes(path.read_bytes() + b"\n")
            expected = "reference_hash_mismatch"
        else:
            path.unlink()
            path.symlink_to(pin_file(reference["file"]))
            expected = "symlink_reference"
    with pytest.raises(RubricError, match=expected):
        load_rubric(write_document(root, document), root=root)


def test_stable_section_reference_hashes_exact_existing_bytes(tmp_path, document):
    reference = document["prose"]["description"]
    raw = (pin_file(reference["file"])).read_bytes()
    selected = raw[raw.index(b"## Terms\n") : raw.index(b"## Missing records")]
    reference.update(block="section:## Terms", sha256=hashlib.sha256(selected).hexdigest())
    spec = load_rubric(write_document(tmp_path, document), root=tmp_path)
    assert spec.prose["description"] == selected


def test_policy_constants_preserve_l434_and_l435():
    from aiw_scoring.tier_levels import POINTS

    spec = load_rubric()
    level = spec.specification["level_rule"]
    reliability = spec.specification["reliability"]
    assert dict(level["weights"]) == POINTS
    assert [band["min_points"] for band in level["bands"]] == [0, 1, 3, 6, 9]
    assert level["level_5"]["require_hard_pass"]
    assert level["level_5"]["block_on_unknown_fault"]
    assert reliability["repeat"]["minimum"] == 0.95
    assert reliability["repeat"]["include_lower_bounds"]
    assert reliability["panel"]["minimum"] == "ladder_mean_kappa_minus_one_over_resolved_n"
    assert reliability["undefined_kappa"] == "fail"
    assert reliability["invalid_cells"]["maximum_share"] == 0.01
    assert set(spec.policies["evidence"]["file_events"]) == {
        "opened",
        "viewed",
        "person_edit",
        "person_restore",
    }
    assert not spec.policies["evidence"]["messages_count_as_open"]
    assert spec.policies["filters"]["after_file"]["fallback"] == "all_known_files"
    sources = spec.specification["sources"]
    assert sources["protected_content_in_final"]["kind"] == "protected_content"
    assert sources["cannot_assess_items"]["unique"]
    assert spec.policies["filters"]["ai_or_revision"]["allow"] == ("A", "R")
    assert spec.policies["unknown_policies"]["file_read"]["missing_final"] == "when_no"
    assert spec.policies["unknown_policies"]["final_fault"]["missing_final"] == "when_no"
    assert "marker" not in spec.policies["unknown_policies"]["standing_final"]["precedence"]


def test_external_wire_references_fail_without_network(reference_tree, document):
    template = next(t for t in document["templates"] if t["kind"] == "wire")
    repin(reference_tree, template["pin"], b'{"$ref":"https://example.invalid/schema"}')
    with pytest.raises(RubricError, match="external_wire_reference"):
        load_rubric(write_document(reference_tree, document), root=reference_tree)


def test_missing_profile_reducer_is_a_contract_error(tmp_path, document):
    document["items"][0]["policy"] = "graded_steps_issue_graded"
    with pytest.raises(RubricError, match="unresolved_reference: item_reducer"):
        load_rubric(write_document(tmp_path, document), root=tmp_path)
