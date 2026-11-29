"""The closed L523 description_contract key of the draft 13 overlay and its saved-run flag."""

import json

import pytest
from item21_fixture import DRAFT13, without_item_21
from rubric_fixture import copy_references, inline_document, repin
from test_engine_draft13 import case_for

from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import SCHEMAS, RubricError, load_rubric

DRAFT11 = SCHEMAS / "study1-draft11.json"


def contract_tree(root, change):
    """The draft 13 overlay in an isolated tree; ``change`` edits its description_contract."""
    document = json.loads(DRAFT13.read_bytes())
    copy_references(document, root)
    copy_references(json.loads((root / document["base"]["file"]).read_bytes()), root)
    copy_references(inline_document(), root)
    change(root, document["description_contract"])
    path = root / "rubric.json"
    path.write_text(json.dumps(document))
    return path


def plan(edit):
    def change(root, contract):
        value = json.loads((root / contract["generation"]["file"]).read_bytes())
        edit(value)
        repin(root, contract["generation"], (json.dumps(value, indent=2) + "\n").encode())

    return change


def section(value, dim):
    return next(row for row in value["dimensions"] if row["dimension"] == dim)["sections"][0]


def fault(**changes):
    return lambda root, contract: contract["faults"][0].update(changes)


def tampered(name):
    def change(root, contract):
        path = root / contract[name]["file"]
        path.write_bytes(path.read_bytes() + b"\n")

    return change


def test_the_unchanged_tree_loads(tmp_path):
    spec = load_rubric(contract_tree(tmp_path, lambda root, contract: None), root=tmp_path)
    gates = {row["id"]: dict(row) for row in spec.specification["gates"]}
    # des_21 is the des_15 gate row with its own id, source and prose.
    assert gates["des_21"] == gates["des_15"] | dict(
        id="des_21", source="des_off_topic", prose="description_d13"
    )
    sources = spec.specification["sources"]
    assert sources["des_off_topic"] == sources["des_abusive"]


@pytest.mark.parametrize(
    "change,error",
    [
        (plan(lambda v: section(v, "delegation")["range"].__setitem__(1, 17774)), "generation"),
        (plan(lambda v: v["schema_sections"][0]["description"]["range"].reverse()), "generation"),
        (lambda root, c: c["prose"].update(description=c["prose"]["description_d13"]), "prose"),
        (fault(id="des_15"), "fault"),
        # A fault id is a cell key: no reserved cell field, text key, source, item,
        # record field, graded step or retired id.
        *((fault(id=name), "fault") for name in ("level", "note", "raw_answer_sha256")),
        *((fault(id=name), "fault") for name in ("marker_adjustments", "des_abusive")),
        *((fault(id=name), "fault") for name in ("des_1", "dis_8", "des_14")),
        (fault(source="des_abusive"), "fault"),
        (fault(prose="description"), "fault"),
        (lambda root, c: c["faults"].append(dict(c["faults"][0], source="des_x")), "fault"),
    ],
)
def test_contract_guards_refuse(tmp_path, change, error):
    with pytest.raises(RubricError, match=f"^description_contract_{error}$"):
        load_rubric(contract_tree(tmp_path, change), root=tmp_path)


def test_the_overlay_cannot_retire_a_contract_fault(tmp_path):
    path = contract_tree(tmp_path, lambda root, contract: None)
    document = json.loads(path.read_bytes())
    document["remove_gates"].append("des_21")
    path.write_text(json.dumps(document))
    with pytest.raises(RubricError, match="^description_contract_fault$"):
        load_rubric(path, root=tmp_path)


@pytest.mark.parametrize("name", ["derive", "coverage", "changes", "wire", "generation"])
def test_every_contract_pin_is_checked(tmp_path, name):
    with pytest.raises(RubricError, match="^reference_hash_mismatch: "):
        load_rubric(contract_tree(tmp_path, tampered(name)), root=tmp_path)


@pytest.mark.parametrize(
    "change",
    [
        lambda root, c: c.update(extra=1),
        lambda root, c: c.pop("changes"),
        lambda root, c: c.update(faults=[]),
        fault(profile="act_ids"),
        fault(effect=dict(kind="block_level_5", level=5)),
        fault(effect=dict(kind="block_level_4")),
        lambda root, c: c["faults"][0].update(extra=1),
    ],
)
def test_the_contract_key_is_closed(tmp_path, change):
    with pytest.raises(RubricError, match=r"^schema: data\.description_contract"):
        load_rubric(contract_tree(tmp_path, change), root=tmp_path)


@pytest.mark.parametrize("active", [False, True])
def test_without_the_contract_draft_13_has_the_draft_11_description(active):
    spec = load_rubric(DRAFT13, description_contract=False)
    assert "description_contract" not in spec.specification["derivation"]
    assert "des_21" not in {row["id"] for row in spec.specification["gates"]}
    assert "des_off_topic" not in spec.specification["sources"]
    facts = case_for("diligence", active=active)["facts"]
    old, new = (generate_prompts(s, facts) for s in (load_rubric(DRAFT11), spec))
    assert new.template == old.template and new.instructions == old.instructions
    assert json.dumps(new.schemas) == json.dumps(old.schemas)


def test_only_a_draft_13_overlay_with_the_contract_can_drop_it(tmp_path):
    with pytest.raises(RubricError, match="^description_contract_requires_derivation$"):
        load_rubric(DRAFT11, description_contract=False)
    with pytest.raises(RubricError, match="^description_contract_missing$"):
        load_rubric(without_item_21(tmp_path), description_contract=False)
