"""Data-only triggers select prompt pieces, properties and cached validators."""

import json
import shutil

import pytest
from draft7_fixture import empty
from library_fixture import acme_unit, library_files, library_unit
from test_engine_facts import OVERLAY, STUDY1_MAP, v2
from unit_fixture import BINDING, RUBRIC

from aiw_scoring import library
from aiw_scoring.engine_facts import build_effective_facts
from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.evidence_primitives import active as evidence_active
from aiw_scoring.evidence_validation import _validator
from aiw_scoring.library_assembly import assemble
from aiw_scoring.library_selection import judge_sources
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import RubricError
from aiw_scoring.rubric_generation import active, trigger_on
from aiw_scoring.unit import compile_unit


@pytest.fixture
def triggered(tmp_path, monkeypatch, request):
    root = tmp_path / "library"
    shutil.copytree(library.library_root(), root)
    monkeypatch.setattr(library, "library_root", lambda: root)
    item = getattr(request, "param", "des_3")
    path = root / f"entries/{item}.json"
    entry = json.loads(path.read_bytes())
    entry["trigger"] = dict(facts_field="probe_field", when="nonempty")
    path.write_text(json.dumps(entry))
    snapshot = library.load_snapshot()
    snapshot["items"][item] = library.item_hash(entry, snapshot, library.shipped_rubric())
    path = root / "snapshots/s1.json"
    document = json.loads(path.read_bytes())
    document["items"] = snapshot["items"]
    path.write_text(json.dumps(document))
    unit = library_unit()
    facts = check_facts(unit.rubric, 1, unit.facts[1], facts_overlay(unit.binding))
    return unit.rubric, facts


def test_new_facts_field_turns_entry_on_and_off(triggered, tmp_path):
    spec, facts = triggered
    path = tmp_path / "facts.json"
    for rows in ([], [dict(id="probe")], []):
        path.write_text(json.dumps(dict(facts, probe_field=rows)))
        effective = json.loads(path.read_bytes())
        package = generate_prompts(spec, effective)
        schema = package.schemas["description"]
        assert ("des_new_content" in schema["properties"]) == bool(rows)
        assert ("des_new_content" in schema["required"]) == bool(rows)
        enum = schema["properties"]["cannot_assess_items"]["items"]["properties"]["item"]["enum"]
        assert ("des_3" in enum) == bool(rows)
        assert (b"### Item 3." in package.instructions["description"]) == bool(rows)
        assert ("des_new_content" in judge_sources(spec, "description", effective)) == bool(rows)
        answer = {key: value for key, value in dict(empty("description"), des_off_topic=[]).items()
                  if key in schema["properties"]}
        # Cache entries must follow the new trigger in both directions.
        validate = _validator(spec, "description", effective)
        validate(answer)
        if rows:
            del answer["des_new_content"]
            with pytest.raises(ValueError):
                validate(answer)


def test_facts_overlay_accepts_snapshot_trigger_only(triggered):
    fields = json.loads(json.dumps(OVERLAY))
    fields["1"]["probe_field"] = [dict(id="probe")]
    facts = build_effective_facts(v2(1), fields, STUDY1_MAP)
    assert facts["probe_field"] == fields["1"]["probe_field"]
    fields["1"]["unlisted_field"] = []
    with pytest.raises(ValueError, match="^facts_overlay_fields_invalid$"):
        build_effective_facts(v2(1), fields, STUDY1_MAP)


def test_facts_overlay_accepts_a_trigger_owned_only_by_a_second_snapshot(tmp_path, monkeypatch):
    root = tmp_path / "library"
    shutil.copytree(library.library_root(), root)
    monkeypatch.setattr(library, "library_root", lambda: root)
    entry = json.loads((root / "entries/des_3.json").read_bytes())
    entry["id"] = entry["item"]["id"] = "des_99"
    entry["trigger"] = dict(facts_field="probe2", when="nonempty")
    (root / "entries/des_99.json").write_text(json.dumps(entry), encoding="utf-8")
    snapshot = json.loads((root / "snapshots/s1.json").read_bytes())
    snapshot["id"] = "s2"
    snapshot["items"][entry["id"]] = library.item_hash(entry, library.load_snapshot())
    snapshot["entry_order"].append(entry["id"])
    snapshot["item_order"].append(entry["id"])
    (root / "snapshots/s2.json").write_text(json.dumps(snapshot), encoding="utf-8")
    assert entry["id"] not in library.load_snapshot("s1")["items"]
    assert entry["id"] in library.load_snapshot("s2")["items"]
    fields = json.loads(json.dumps(OVERLAY))
    fields["1"]["probe2"] = [dict(id="probe")]
    assert build_effective_facts(v2(1), fields, STUDY1_MAP)["probe2"] == fields["1"]["probe2"]


@pytest.mark.parametrize("triggered", ["del_6"], indirect=True)
def test_shared_source_stays_for_an_active_owner(triggered, tmp_path):
    from types import SimpleNamespace

    from test_library_validation import world
    from unit_fixture import package_binding

    from aiw_scoring.engine_score import prepare_session
    from aiw_scoring.scoring import derive_score

    spec, facts = triggered
    bound = package_binding()
    records, task1, _ = world(tmp_path, SimpleNamespace(
        rubric=spec, facts=bound.facts, binding=bound.binding))
    for rows in ([], [dict(id="probe")]):
        effective = dict(facts, probe_field=rows)
        package = generate_prompts(spec, effective)
        assert "del_choices" in package.schemas["delegation"]["properties"]
        answer = empty("delegation")
        prepared = prepare_session(records, rubric=spec, effective=effective,
                                   dimension_order=list(package.instructions), task1=task1)
        cell = derive_score(spec, "delegation", answer, effective, prepared.context)
        assert ("del_6" in cell["item_statuses"]) == bool(rows)
        assert "del_9" in cell["item_statuses"]


def test_must_not_share_alias_keeps_bytes():
    unit = acme_unit()
    facts = check_facts(unit.rubric, 1, unit.facts[1], facts_overlay(unit.binding))
    before = generate_prompts(unit.rubric, facts)
    snapshot = library.load_snapshot()
    for pieces in snapshot["layout"].values():
        for piece in pieces:
            if piece["section"]["when"] == "must_not_share":
                piece["section"]["when"] = "nonempty:must_not_share"
    assert assemble(unit.rubric, snapshot["layout"], facts) == before.instructions
    assert trigger_on("must_not_share", facts) == trigger_on("nonempty:must_not_share", facts)


def test_library_plan_must_match_snapshot():
    from dataclasses import replace

    from aiw_scoring.library_selection import check_unit_library

    spec = library_unit().rubric
    plans = [row for row in spec.specification["templates"] if row["kind"] == "generation"]
    templates = dict(spec.templates)
    templates[plans[0]["id"]] += b"\n"
    with pytest.raises(RubricError, match="^unit_library_plan_mismatch$"):
        check_unit_library(replace(spec, templates=templates))


def test_snapshot_owners_control_library_request(tmp_path, monkeypatch):
    root = tmp_path / "library"
    shutil.copytree(library.library_root(), root)
    monkeypatch.setattr(library, "library_root", lambda: root)
    layout_path = root / "snapshots/s1-layout.json"
    layout = json.loads(layout_path.read_bytes())
    for piece in layout["description"]:
        if "des_new_content" in piece["owners"]:
            piece["owners"] = ["des_steps"]
    layout_path.write_text(json.dumps(layout))
    snapshot_path = root / "snapshots/s1.json"
    snapshot = json.loads(snapshot_path.read_bytes())
    snapshot["layout_pin"]["sha256"] = library.sha(layout_path.read_bytes())
    snapshot_path.write_text(json.dumps(snapshot))
    files = library_files({"des_11"})
    unit = compile_unit(files, RUBRIC, BINDING)
    facts = check_facts(unit.rubric, 1, unit.facts[1], facts_overlay(unit.binding))
    assert b"### Item 3." not in generate_prompts(unit.rubric, facts).instructions["description"]


def test_generation_and_evidence_keep_their_error_behavior():
    facts = dict(must_not_share="malformed", probe_field="malformed")
    assert evidence_active(dict(activation="must_not_share"), facts)
    for condition in ("must_not_share", "no_must_not_share", "nonempty:probe_field"):
        with pytest.raises(RubricError, match="^generation_activation_requires_list$"):
            active(condition, facts)


@pytest.mark.parametrize("triggered", ["dil_10"], indirect=True)
@pytest.mark.parametrize("first_on", [True, False])
def test_entry_only_code_fault_trigger_is_order_independent(triggered, tmp_path, first_on):
    from types import SimpleNamespace

    import unit_fixture
    from test_library_validation import world

    from aiw_scoring.engine_score import prepare_session
    from aiw_scoring.library_selection import validator_key
    from aiw_scoring.scoring import derive_score

    spec, facts = triggered
    bound = unit_fixture.package_binding()
    records, task1, _ = world(tmp_path, SimpleNamespace(
        rubric=spec, facts=bound.facts, binding=bound.binding))
    facts = dict(facts, must_not_share=[dict(id="probe", markers=["probe"])])
    prepared = prepare_session(records, rubric=spec, effective=facts,
                               dimension_order=["diligence"], task1=task1)
    answer = json.loads(unit_fixture.answers(facts)["diligence"])
    answer["dil_unshared_removals"] = []
    keys = []
    for on in (first_on, not first_on, first_on):
        effective = dict(facts, probe_field=[dict(id="probe")] if on else [])
        _validator(spec, "diligence", effective)(answer)
        cell = derive_score(spec, "diligence", answer, effective, prepared.context)
        assert cell["item_statuses"].get("dil_10") == ("no" if on else None)
        keys.append(validator_key(spec, effective))
    assert keys[0] != keys[1]
    assert keys[0] == keys[2]


def test_new_compile_refuses_edited_snapshot_with_old_pin(triggered):
    files = library_files()
    compile_unit(files, RUBRIC, BINDING)
    path = library.library_root() / "snapshots/s1.json"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(RubricError, match="^unit_library_snapshot_unknown$"):
        compile_unit(files, RUBRIC, BINDING)
