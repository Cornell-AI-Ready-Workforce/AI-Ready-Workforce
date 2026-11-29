"""compile_unit refusals, per-unit tiers, derive-only unit items and a Task-1-only unit."""

import hashlib
import json

import pytest
from test_engine_packet import A1, write_snapshot
from test_engine_score import COHORT, LEVELS, snapshot_rows
from test_version_pins import PINS
from unit_fixture import (
    BINDING,
    NEW_ITEM,
    RUBRIC,
    SHEETS,
    TIERS,
    recovery_day_files,
    score_and_write,
    sha,
    text,
    unit_with_tiers,
)

from aiw_scoring.archive import packet_inputs_from_snapshot
from aiw_scoring.binding_resolution import compute_facts_sha256
from aiw_scoring.cards_b_prompts import CardsError, step_questions
from aiw_scoring.rubric import RubricError
from aiw_scoring.score_versions_chunks import step_tiers
from aiw_scoring.tiers import validate_tiers
from aiw_scoring.unit import compile_unit, unit_sha256
from aiw_scoring.version_pins import unit_pins

BASE = "src/aiw_research/schemas/rubrics/study1-draft11.json"
BASE_TEXT = text("schemas/rubrics/study1-draft11.json")
PACKAGE_BINDING = "src/aiw_research/schemas/rubrics/study1-binding.json"


def edited(path, edit):
    """recovery_day_files with the JSON file at ``path`` changed in place by ``edit``."""
    files = recovery_day_files()
    document = json.loads(files[path])
    edit(document)
    files[path] = json.dumps(document)
    return files


def refused(code, files, rubric=RUBRIC, binding=BINDING):
    with pytest.raises(RubricError) as caught:
        compile_unit(files, rubric, binding)
    assert str(caught.value) == code


def flip(document, *keys):
    target = document
    for key in keys[:-1]:
        target = target[key]
    target[keys[-1]] = "0" * 64


@pytest.mark.parametrize(
    "code, files",
    [
        (
            "outside_pin_extra: scenario/wording.json",
            {**recovery_day_files(), "scenario/wording.json": "{}"},
        ),
        # A unit file cannot replace a package file: the package pin is read, the file is not.
        ("outside_pin_extra: " + BASE, {**recovery_day_files(), BASE: "{}"}),
        (
            "outside_pin_missing: " + SHEETS[2],
            {path: value for path, value in recovery_day_files().items() if path != SHEETS[2]},
        ),
        (
            "reference_hash_mismatch: " + SHEETS[1],
            {**recovery_day_files(), SHEETS[1]: recovery_day_files()[SHEETS[1]] + " "},
        ),
        ("binding_json_invalid", {**recovery_day_files(), BINDING: "{"}),
        ("binding_schema_invalid", edited(BINDING, lambda doc: doc.update(extra=1))),
        (
            "binding_tier_source_mismatch",
            edited(BINDING, lambda doc: flip(doc, "tier_source", "sha256")),
        ),
        (
            "binding_revision_mismatch",
            edited(BINDING, lambda doc: doc.update(rubric_revision="x_1")),
        ),
        (
            "reference_hash_mismatch: " + BASE,
            edited(RUBRIC, lambda doc: flip(doc, "base", "sha256")),
        ),
        # The derivation base stays the engine base, even with the same bytes in the unit.
        (
            "package_reference_required: scenario/base.json",
            {
                **edited(RUBRIC, lambda doc: doc["base"].update(
                    file="scenario/base.json", sha256=sha(BASE_TEXT)
                )),
                "scenario/base.json": BASE_TEXT,
            },
        ),
        ("unit_files_invalid", [("scenario/rubric.json", "{}")]),
        ("unit_files_invalid", {**recovery_day_files(), RUBRIC: b"{}"}),
        ("unit_files_invalid", {**recovery_day_files(), RUBRIC: "\ud800"}),
        ("unit_files_invalid", {**recovery_day_files(), 7: "{}"}),
    ],
)
def test_a_bad_unit_is_refused_with_its_engine_code(code, files):
    refused(code, files)


@pytest.mark.parametrize(
    "code, rubric, binding",
    [
        ("binding_requires_derivation", BASE, BINDING),
        ("unit_binding_missing: scenario/missing.json", RUBRIC, "scenario/missing.json"),
        # A binding by package path: unit_sha256 would not cover its bytes.
        ("unit_binding_missing: " + PACKAGE_BINDING, RUBRIC, PACKAGE_BINDING),
        ("unsafe_reference: ../" + RUBRIC, "../" + RUBRIC, BINDING),
        ("unit_files_invalid", None, BINDING),
    ],
)
def test_a_bad_rubric_or_binding_path_is_refused(code, rubric, binding):
    refused(code, recovery_day_files(), rubric, binding)


def _contract(document, **pins):
    document["description_contract"].update(pins)


def _level_5(document):
    document["level_rule"]["bands"][-1]["min_yes"] += 1


@pytest.mark.parametrize(
    "field, edit",
    [
        ("description_contract", lambda doc: doc.pop("description_contract")),
        (
            "description_contract",
            lambda doc: doc["description_contract"]["faults"][0].update(id="des_22"),
        ),
        # Another package file with its own sha: the pin reads, the lock refuses.
        (
            "description_contract",
            lambda doc: _contract(doc, changes=doc["description_contract"]["derive"]),
        ),
        ("remove_gates", lambda doc: doc.update(remove_gates=[])),
        ("gate_effects", lambda doc: doc.update(gate_effects=doc["gate_effects"][:1])),
        ("gate_effects", lambda doc: doc.pop("gate_effects")),
        ("code_faults", lambda doc: doc.pop("code_faults")),
        ("code_flags", lambda doc: doc.update(code_flags=[])),
        ("gap_flags", lambda doc: doc["gap_flags"][0].update(blocking="reason_gap")),
        ("level_rule", lambda doc: doc.pop("level_rule")),
        ("level_rule", _level_5),
    ],
)
def test_a_unit_rubric_keeps_every_engine_field_of_draft13(field, edit):
    # Each edit compiles without the lock; base is locked by package_reference_required and
    # its sha256 (the cases above), since the package has one schema 1 base.
    refused("unit_rubric_locked: " + field, edited(RUBRIC, edit))


def test_a_unit_file_read_in_another_role_is_refused():
    wire = "scenario/wire.json"
    files = edited(RUBRIC, lambda doc: doc["description_contract"]["wire"].update(file=wire))
    engine = json.loads(files[RUBRIC])["description_contract"]["wire"]
    files[wire] = text("schemas/steps_v6/description-d13.schema.json")
    assert sha(files[wire]) == engine["sha256"]
    refused("unit_pin_role_invalid: " + wire, files)


def _without_dil_9(files):
    document = json.loads(files[RUBRIC])
    document["items"] = [row for row in document["items"] if row["id"] != "dil_9"]
    return {**files, RUBRIC: json.dumps(document)}


@pytest.mark.parametrize(
    "files",
    [
        # The tiers file drops dil_9 too, so only the lock refuses.
        lambda: _without_dil_9(unit_with_tiers(lambda tiers: tiers.pop("dil_9"), item=False)),
        lambda: edited(RUBRIC, lambda doc: doc["items"][0].update(unknown_from="dis_8")),
    ],
    ids=["dil_9_removed", "dis_13_changed"],
)
def test_a_unit_cannot_remove_or_change_a_draft13_item(files):
    refused("unit_rubric_locked: items", files())


def test_a_unit_adds_its_item_after_the_draft13_items():
    unit = compile_unit(unit_with_tiers(), RUBRIC, BINDING)
    assert [row["id"] for row in unit.rubric.specification["derivation"]["items"]] == [
        "dis_13",
        "dil_9",
        NEW_ITEM,
    ]


def test_a_unit_may_change_its_owner_locks():
    unit = compile_unit(
        edited(RUBRIC, lambda doc: doc.update(owner_locks=["L537"])), RUBRIC, BINDING
    )
    assert unit_pins(unit)["rubric_sha256"] != PINS["rubric_sha256"]


@pytest.mark.parametrize(
    "code, edit",
    [
        ("derivation_tier_inventory", lambda tiers: tiers.pop("dil_6")),
        ("draft11_tier_invalid: " + NEW_ITEM, lambda tiers: tiers[NEW_ITEM].update(guess=0)),
        (
            "draft11_pending_item_invalid: dil_6",
            lambda tiers: tiers["dil_6"].update(tier="pending"),
        ),
        ("draft11_tier_invalid: dil_6", lambda tiers: tiers["dil_6"].update(note="x")),
    ],
)
def test_a_bad_unit_tiers_file_is_refused_as_a_rubric_error(code, edit):
    refused(code, unit_with_tiers(edit))


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    root = tmp_path_factory.mktemp("unit-items")
    snapshot = write_snapshot(root / "aiw-run-synthetic", snapshot_rows())
    return packet_inputs_from_snapshot(snapshot, [A1], COHORT)[A1]


def test_unit_tiers_and_a_derive_only_item_score_and_reach_the_cards(session):
    def hard_dil_6(tiers):
        tiers["dil_6"]["tier"] = "hard"

    files = unit_with_tiers(hard_dil_6)
    unit = compile_unit(files, RUBRIC, BINDING)
    pins = unit_pins(unit)
    assert pins["tier_source_sha256"] == sha(files[TIERS]) != PINS["tier_source_sha256"]
    assert pins["rubric_sha256"] == sha(files[RUBRIC]) != PINS["rubric_sha256"]
    assert (pins["levels_table_sha256"], pins["facts_sha256"]) == (
        PINS["levels_table_sha256"],
        PINS["facts_sha256"],
    )
    assert unit.scenario_id == unit.binding_id == "unit_demo"
    assert dict(unit.rubric.tiers[NEW_ITEM]) == dict(tier="hard", guess=True)
    # The retier path checks the frozen tiers of the compiled derivation again.
    validate_tiers(unit.rubric, {key: dict(row) for key, row in unit.rubric.tiers.items()})
    assert step_tiers(unit.rubric)[NEW_ITEM] == ("diligence", "hard")
    questions = dict(step_questions(), **{NEW_ITEM: "Did you check each vendor?"})
    scored, entry, bodies, payload = score_and_write(unit, *session, questions)
    items = {row["id"]: row for row in scored.cells["diligence"]["items"]}
    assert (items[NEW_ITEM]["status"], items[NEW_ITEM]["tier"]) == ("no", "hard")
    assert items["dil_6"]["tier"] == "hard"
    # Diligence yes counts go from 4/2/0 to 4/3/1 (all, medium or hard, hard): level 5.
    assert {dim: level["level"] for dim, level in scored.levels.items()} == dict(
        LEVELS, diligence=5
    )
    steps = {step["step_id"]: step for body in bodies for step in _steps(body)}
    assert steps[NEW_ITEM]["question"] == "Did you check each vendor?"
    assert entry["dimensions"]["diligence"]["item_statuses"][NEW_ITEM] == "no"
    assert len(payload.cards) == 4


def _steps(body):
    user = body["messages"][1]["content"]
    return json.loads(user.split("\n## Evidence\n", 1)[1].rsplit("\n## Task\n", 1)[0])["steps"]


def test_a_unit_item_without_a_question_refuses_the_cards(session):
    unit = compile_unit(unit_with_tiers(), RUBRIC, BINDING)
    with pytest.raises(CardsError, match="^cards_question_missing$"):
        score_and_write(unit, *session)


def test_a_task1_only_unit_takes_its_pins_from_the_bound_task():
    def task1_only(document):
        document["facts"] = document["facts"][:1]

    files = edited(BINDING, task1_only)
    refused("outside_pin_extra: " + SHEETS[2], files)
    del files[SHEETS[2]]
    unit = compile_unit(files, RUBRIC, BINDING)
    assert sorted(unit.facts) == [1]
    pins = unit_pins(unit)
    assert pins["facts_sha256"] == compute_facts_sha256({1: files[SHEETS[1]].encode()})
    assert pins["prompt_sha256"] != PINS["prompt_sha256"]
    assert pins["rubric_sha256"] == PINS["rubric_sha256"]


UNIT = {
    "version_label": "unit_demo_v1",
    "rubric": "scenario/r.json",
    "binding": "scenario/b.json",
    "files": {"scenario/r.json": "{}", "scenario/b.json": "caf\u00e9"},
}
# Keys sorted at each level, no spaces, UTF-8 text kept as is (not \\u00e9).
CANONICAL = (
    b'{"binding":"scenario/b.json","files":{"scenario/b.json":"caf\xc3\xa9",'
    b'"scenario/r.json":"{}"},"rubric":"scenario/r.json","version_label":"unit_demo_v1"}'
)


def test_unit_sha256_hashes_the_canonical_unit_json():
    expected = hashlib.sha256(CANONICAL).hexdigest()
    assert unit_sha256(UNIT) == expected
    assert unit_sha256(dict(reversed(UNIT.items()))) == expected
    # A tiers or wording of None is left out, as ScoringUnit.model_dump leaves it out.
    assert unit_sha256(dict(UNIT, tiers=None, wording=None)) == expected
    assert unit_sha256(dict(UNIT, tiers="scenario/r.json")) != expected
    assert unit_sha256(dict(UNIT, files=dict(UNIT["files"], **{"scenario/b.json": "cafe"}))) != (
        expected
    )

# The engine before the library build edits gives these pins for the repository fixture.
ACME_PINS = {
    "rubric_sha256": "f8c347e1689a833dc96d74ea2de3b2dd6d65eeffac016fa0967a46d1e5091845",
    "prompt_sha256": "c6f04082242b19c52bb18e6a181ac8fd23cd3de0a6a2340c69e8d6deb36af383",
    "levels_table_sha256": "aecef4ee0ad7637c8ce2b83f934be13872f254e73386fd48f24edff2d5c12899",
    "binding_sha256": "a251125cfd5e5d787ffdde980e0a2764d218add68825dad8dce802d6c206a1b6",
    "tier_source_sha256": "e757c9f98343941ae14970d454a70aa5d7097543df974aa32e931d03f1737393",
    "facts_sha256": "6ab3f71a4d3f970769d170736fc700922033f316a328f2801606755e82756e46"
}
ACME_SHA = "fd36082f1ab69759f84105d25052ddb5c96b4690071235f3050b4cbf155bb7c7"


def test_acme_ferry_keeps_captured_unit_pins():
    from library_fixture import acme_files, acme_unit

    unit = dict(version_label="acme_ferry_v1", rubric="scenario/acme_ferry-rubric.json",
                binding="scenario/acme_ferry-binding.json", files=acme_files())
    assert unit_pins(acme_unit()) == ACME_PINS
    assert unit_sha256(unit) == ACME_SHA


def test_l630_library_unit_compiles_with_only_one_changed_item_digest():
    from l630_fixture import acme_v8_unit

    from aiw_scoring.library import load_snapshot
    from aiw_scoring.library_selection import library_choice

    unit = acme_v8_unit("s2")
    choice = library_choice(unit.rubric)
    assert choice["snapshot"]["file"].endswith("/s2.json")
    assert choice["items"]["dis_13"].startswith("60b32d98")
    assert len(choice["items"]) == 33
    s1, s2 = load_snapshot("s1"), load_snapshot("s2")
    assert [key for key in s1["items"] if s1["items"][key] != s2["items"][key]] == ["dis_13"]


@pytest.mark.parametrize("mixed,code", [
    ("generation", "description_contract_generation"),
    ("snapshot", "unit_library_plan_mismatch"),
    ("locks", "unit_rubric_locked"),
])
def test_mixed_engines_refuse(mixed, code):
    from l630_fixture import pin, recovery_files

    from aiw_scoring.library import load_snapshot

    files = recovery_day_files() if mixed != "generation" else recovery_files()
    data = json.loads(files[RUBRIC])
    if mixed == "generation":
        data["description_contract"]["generation"] = pin("rubrics/study1-draft13-generation.json")
    elif mixed == "snapshot":
        data["library"] = dict(snapshot=pin("library/snapshots/s2.json"),
                               items=load_snapshot("s2")["items"])
    else:
        data["owner_locks"].append("L630")
    files[RUBRIC] = json.dumps(data)
    with pytest.raises(RubricError, match="^" + code + "(?::|$)"):
        compile_unit(files, RUBRIC, BINDING)
