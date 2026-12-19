"""Library data rebuilds the current engine and card inputs without app imports."""

import json
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

import pytest
from unit_fixture import BINDING, RUBRIC, recovery_day_files

from aiw_scoring.cards_b_data import CHAINS
from aiw_scoring.engine_api import compile_unit
from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.judge_checkpoint import FOCUS
from aiw_scoring.library import (
    check_snapshot,
    export_library,
    item_hash,
    load_entries,
    load_snapshot,
    rebuild_inputs,
    shipped_rubric,
)
from aiw_scoring.rubric import RubricError
from aiw_scoring.rubric_generation import selected_bytes
from aiw_scoring.step_fields_v6 import FIELD_ITEMS


def test_entries_rebuild_engine_rows_tiers_questions_and_code_tables():
    entries = load_entries()
    built = rebuild_inputs(entries, load_snapshot())
    spec = shipped_rubric()
    assert len(entries) == 36
    assert sum(e["kind"] not in ("gate", "code_fault") for e in entries.values()) == 30
    for key in ("items", "gates"):
        assert built[key] == json.loads(json.dumps(spec.specification[key], default=list_or_dict))
    package = files("aiw_scoring")
    assert built["tiers"] == json.loads(
        package.joinpath("schemas/rubrics/study1-draft13-tiers.json").read_bytes()
    )
    questions = json.loads(package.joinpath("schemas/cards_b/step_questions.json").read_bytes())
    assert built["questions"] == {key: questions[key] for key in questions.keys() - {"dis_14"}}
    assert built["field_items"] == {
        field: [i for i in owners if i in entries]
        for field, owners in FIELD_ITEMS.items() if set(owners) & entries.keys()
    }
    assert built["chains"] == [list(chain) for chain in CHAINS]
    assert built["focus"] == list(FOCUS)
    assert entries["dil_4"]["locks"] == ["L404"]
    assert all(e["opportunity_need"] and e["opportunity_need"] != "?" for e in entries.values())
    for entry in entries.values():
        assert entry["name"]
        for source, definition in entry["policy"]["sources"].items():
            assert definition == json.loads(json.dumps(
                spec.specification["sources"][source], default=list_or_dict,
            ))
        for name, definition in entry["policy"]["filters"].items():
            assert definition == json.loads(json.dumps(
                spec.policies["filters"][name], default=list_or_dict,
            ))
        assert entry["status"] == ("held" if entry["id"] == "del_5" else "core")
        assert entry["scenarios"] == (
            ["recovery_day"] if entry["id"] in ("des_3", "des_11")
            else ["acme_hr"] if entry["id"] in ("dil_4", "dil_5", "dil_10")
            else ["recovery_day", "acme_hr"]
        )
        expected = {
            "recovery_day": dict(
                scenario="recovery_day", unit_label="recovery_day_v1", lock="L526",
            ),
            "acme_hr": dict(scenario="acme_hr", unit_label="acme_hr_v7", lock="L554"),
        }
        assert entry["passes"] == [expected[scenario] for scenario in entry["scenarios"]]


def list_or_dict(value):
    return dict(value) if hasattr(value, "keys") else list(value)


def test_installed_wheel_can_read_library_files(tmp_path):
    root = Path(__file__).resolve().parents[3]
    subprocess.run(
        ["uv", "build", "--offline", "--wheel", "--package", "aiw-scoring",
         "--out-dir", str(tmp_path / "dist")], cwd=root, check=True, capture_output=True,
    )
    wheel, = (tmp_path / "dist").glob("*.whl")
    site = tmp_path / "installed"
    subprocess.run(
        ["uv", "pip", "install", "--offline", "--no-deps", "--target", str(site), str(wheel)],
        cwd=tmp_path, check=True, capture_output=True,
    )
    probe = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import aiw_scoring.library as library
assert Path(library.__file__).is_relative_to(Path(sys.argv[1]))
entries = library.load_entries()
snapshot = library.load_snapshot()
assert len(entries) == 36
assert len(snapshot['items']) == 36
library.check_snapshot(entries, snapshot)
print('installed library: 36 entries; s1 verified')
"""
    result = subprocess.run(
        [sys.executable, "-I", "-c", probe, str(site)],
        cwd=tmp_path, check=True, capture_output=True, text=True,
    )
    assert result.stdout.strip() == "installed library: 36 entries; s1 verified"


def test_export_contains_flow_fields_pieces_and_snapshot_hashes():
    entries, snapshot, spec = load_entries(), load_snapshot(), shipped_rubric()
    document = json.loads(json.dumps(export_library(entries, snapshot, spec)))
    assert document["snapshot"]["id"] == "s1"
    assert len(document["entries"]) == 36
    assert document["snapshot"]["layout_pin"] == snapshot["layout_pin"]
    assert document["snapshot"]["items"] == snapshot["items"]
    for entry in document["entries"]:
        assert {"id", "name", "dimension", "kind", "status", "question", "opportunity_need",
                "trigger", "parent", "pieces"} <= entry.keys()
        assert "judge_text" not in entry
        assert entry["parent"] == (
            "dis_8_10" if entry["kind"] == "graded_step"
            else "dil_4" if entry["id"] in ("dil_5", "dil_10") else None
        )
        assert all(piece.keys() == {"text", "activation", "dimension"} for piece in entry["pieces"])
    row = next(e for e in document["entries"] if e["id"] == "des_3")
    assert row["name"] in row["pieces"][0]["text"]


def test_dil_4_export_retains_both_activation_twins_in_layout_order():
    entries, snapshot, spec = load_entries(), load_snapshot(), shipped_rubric()
    document = export_library(entries, snapshot, spec)
    row = next(e for e in document["entries"] if e["id"] == "dil_4")
    active = dict(text=selected_bytes(spec, {"prose": "protected", "block": "P4"}).decode(),
                  activation="must_not_share", dimension="description")
    inactive = dict(text=spec.prose["description_d13"][432:712].decode(),
                    activation="no_must_not_share", dimension="description")
    assert active in row["pieces"]
    assert inactive in row["pieces"]
    assert row["pieces"].index(active) < row["pieces"].index(inactive)


@pytest.mark.parametrize("key,field", [
    ("dis_9", "sources"), ("dis_9", "judge_sources"), ("dis_9", "schema_fields"),
    ("des_3", "tier_profiles"), ("dil_4", "trigger"), ("dil_6", "trigger"),
])
def test_compiled_selection_fields_cannot_be_changed_even_when_repinned(key, field):
    entries, snapshot, spec = load_entries(), load_snapshot(), shipped_rubric()
    entry = entries[key]
    if field in ("sources", "tier_profiles"):
        entry["policy"][field] = {} if field == "sources" else []
    elif field == "trigger":
        entry[field] = None if key == "dil_4" else {"facts_field": "probe", "when": "nonempty"}
    else:
        entry[field] = []
    snapshot["items"][key] = item_hash(entry, snapshot, spec)
    with pytest.raises(RubricError, match=f"library_entry_selection_mismatch:{key}:{field}"):
        check_snapshot(entries, snapshot, spec)


def test_malformed_entry_error_names_the_entry(tmp_path, monkeypatch, capsys):
    import shutil

    from aiw_scoring import library

    root = tmp_path / "library"
    shutil.copytree(library.library_root(), root)
    path = root / "entries/dis_9.json"
    entry = json.loads(path.read_bytes())
    entry.pop("parent_id")
    path.write_text(json.dumps(entry))
    monkeypatch.setattr(library, "library_root", lambda: root)
    assert library.main(["check", "--snapshot", "s2"]) == 1
    error = capsys.readouterr().err
    assert "library_entry_invalid:dis_9:" in error and "parent_id" in error


def test_missing_selected_engine_body_names_the_entry(tmp_path, monkeypatch, capsys):
    import shutil

    from aiw_scoring import library

    root = tmp_path / 'library'
    shutil.copytree(library.library_root(), root)
    path = root / 'entries/dis_1.json'
    entry = json.loads(path.read_bytes())
    entry['bodies'].pop('draft_15')
    path.write_text(json.dumps(entry))
    monkeypatch.setattr(library, 'library_root', lambda: root)
    assert library.main(['check', '--snapshot', 's3']) == 1
    assert capsys.readouterr() == ('', 'library_entry_body_missing:dis_1\n')


def test_compiled_recovery_day_has_no_protected_item_opportunity():
    resolved = compile_unit(recovery_day_files(), RUBRIC, BINDING)
    for task in (1, 2):
        facts = check_facts(resolved.rubric, task, resolved.facts[task],
                            facts_overlay(resolved.binding))
        assert facts["must_not_share"] == []
    for key in ("dil_4", "dil_5", "dil_10"):
        entry = load_entries()[key]
        assert entry["scenarios"] == ["acme_hr"]
        assert entry["passes"] == [
            dict(scenario="acme_hr", unit_label="acme_hr_v7", lock="L554"),
        ]
