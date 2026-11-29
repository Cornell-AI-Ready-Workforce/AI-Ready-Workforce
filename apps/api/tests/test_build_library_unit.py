"""Offline library-unit conversion, scoring parity and no-write refusals (L618)."""

import importlib
import json
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from aiw_scoring.engine_api import compile_unit, step_tiers, unit_sha256
from aiw_scoring.library import library_root, load_entries, load_snapshot, sha
from aiw_scoring.rubric_generation import selected_bytes
from sqlalchemy.engine import Engine

from scripts import aiw_ops  # noqa: F401 (puts aiw_ops_lib on the import path)
import scripts.build_library_unit as build
from aiw_ops_lib import scenario_bundles, scenario_check
from app.schemas.scoring_units import ScoringUnit
from app.schemas.source_packs import SourcePackMaterial
from app.schemas.task_families import TaskFamilyFlowConfig
from app.services.scoring_unit_checks import check_scoring_unit
from family_unit import brief_material, slot_materials, unit_flow_config
from scenario_bundle_fixtures import two_attempt_bundle
from test_aiw_ops_script import SCENARIO_ID
from library_upgrade_assertions import assert_upgraded_rubric

FIXTURES = Path(__file__).resolve().parents[3] / "packages/aiw-scoring/tests/fixtures"
LABEL = "acme_hr_v8"


def folder_bytes(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in folder.rglob("*") if path.is_file()}


def unit_at(folder: Path) -> dict:
    raw = folder_bytes(folder / "scoring")
    return {**yaml.safe_load(raw.pop("unit.yaml")),
            "files": {path: value.decode("utf-8") for path, value in raw.items()}}


def compiled(unit: dict):
    return compile_unit({path: text for path, text in unit["files"].items() if path != unit.get("wording")},
                        unit["rubric"], unit["binding"])


@pytest.fixture
def source_bundle(tmp_path):
    # Keep the public smoke content; add synthetic sources/templates using existing helpers.
    bundle = two_attempt_bundle()
    root = FIXTURES / "library_acme_ferry"
    unit = {**yaml.safe_load((root / "unit.yaml").read_bytes()),
            "files": {path: value.decode("utf-8") for path, value in folder_bytes(root).items()
                      if path != "unit.yaml"}}
    resolved = compiled(unit)
    for task, rows in enumerate(bundle["materials"].values(), 1):
        for index, source in enumerate(resolved.facts[task]["sources"]):
            row = brief_material()
            row.update(id=f"acme_{index}", title=source["title"], file=f"inputs/acme_{index}.md")
            row["metadata"]["path"] = row["title"]
            rows.append(row)
        email = slot_materials()[1]
        email.update(id="rider_notice", file="templates/rider_notice.md")
        email["metadata"]["deliverable"] = "rider_notice"
        rows.append(email)
    flow = unit_flow_config(bundle["manifest"]["flow_config"], unit)
    flow["deliverable_roles"]["rider_notice"] = "welcome_email"
    flow["deliverable_labels"]["rider_notice"] = email["metadata"]["deliverable_label"].lower()
    flow["primary_source_label"] = resolved.binding.specification["primary_source_label"].lower()
    bundle["manifest"]["flow_config"] = flow
    bundle["scoring"] = unit
    folder = tmp_path / "source"
    for relative, text in scenario_bundles._render(bundle).items():
        path = folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    state = dict(scenario_id=SCENARIO_ID, version=7, digest=scenario_bundles.digest(bundle),
                 origin="http://127.0.0.1:8881")
    (folder / ".aiw-scenario.json").write_bytes(json.dumps(state).encode() + b"\r\n")
    (folder / "operator-notes.bin").write_bytes(b"\x00\xff\r\n")
    return folder


def test_built_bundle_passes_checks_and_has_only_requested_diff(source_bundle, tmp_path, capsys, monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("unexpected network or database connection")

    for owner, name in ((socket.socket, "connect"), (socket.socket, "connect_ex"), (socket, "create_connection"),
                        (Engine, "connect"), (Engine, "raw_connection")):
        monkeypatch.setattr(owner, name, denied)
    assert scenario_check.check(SimpleNamespace(dir=source_bundle))["ok"] is True
    before = folder_bytes(source_bundle)
    output = tmp_path / "output"
    assert build.main([str(source_bundle), str(output), LABEL]) == 0
    unit = unit_at(output)
    assert_upgraded_rubric(unit_at(source_bundle), unit)
    assert capsys.readouterr() == (unit_sha256(unit) + "\n", "")
    compiled(unit)
    bundle = scenario_bundles.read_folder(output)
    assert check_scoring_unit(ScoringUnit.model_validate(unit),
                              TaskFamilyFlowConfig.model_validate(bundle["manifest"]["flow_config"]),
                              {key: [SourcePackMaterial.model_validate(row) for row in rows]
                               for key, rows in bundle["materials"].items()}) is None
    assert capsys.readouterr() == ("", "")
    assert scenario_check.check(SimpleNamespace(dir=output))["ok"] is True
    after = folder_bytes(output)
    assert before.keys() == after.keys()
    changed = {path for path in before if before[path] != after[path]}
    assert changed == {"scoring/unit.yaml", "scoring/" + unit["rubric"],
                       "scoring/" + unit["binding"], "manifest.yaml"}
    rubric = json.loads(unit["files"][unit["rubric"]])
    assert rubric["candidates_contract"]["builder"] == "discernment_table"
    selection = rubric["library"]
    snapshot = load_snapshot("s3")
    assert selection["items"] == {key: value for key, value in snapshot["items"].items()
                                  if key not in {"des_3", "des_11"}}
    assert selection["snapshot"]["sha256"] == sha((library_root() / "snapshots/s3.json").read_bytes())
    assert folder_bytes(source_bundle) == before


def test_engine_parity_and_requests_on_synthetic_replies_only(source_bundle, tmp_path, monkeypatch):
    """Proves engine parity on synthetic replies only; no model behavior is compared."""
    output = tmp_path / "output"
    assert build.main([str(source_bundle), str(output), LABEL]) == 0
    monkeypatch.syspath_prepend(str(FIXTURES.parent))
    library_fixture = importlib.import_module("library_fixture")
    unit_fixture = importlib.import_module("unit_fixture")
    original_transport = unit_fixture.Stub
    expected = {str(task): json.loads((FIXTURES / f"library_acme_saved_task{task}.json").read_bytes())
                for task in (1, 2)}
    replayed = []
    for folder in (source_bundle, output):
        resolved = compiled(unit_at(folder))
        requests, replies = [], []

        class Replay(original_transport):
            def send(self, body):
                request = json.loads(body)
                contract = request["response_format"]["json_schema"]
                dimension = contract["name"].removesuffix("_steps")
                answer = json.loads(self.contents[dimension])
                if 'dis_rows' in contract['schema']['properties']:
                    from candidates_final_fixture import answer as rows_answer
                    from candidates_final_fixture import row

                    block = request['messages'][0]['content'].split('<candidates>\n', 1)[1].split(
                        '\n</candidates>', 1)[0]
                    acts = [] if block == 'none' else [line.split(':', 1)[0] for line in block.splitlines()]
                    answer = rows_answer(*(row(act) for act in acts))
                    answer['dis_final'] = []
                # The same synthetic reply is projected onto the unit's actual requested schema.
                answer = {key: value for key, value in answer.items() if key in contract["schema"]["properties"]}
                self.contents[dimension] = json.dumps(answer)
                requests.append(request)
                replies.append((dimension, answer))
                return super().send(body)

        with monkeypatch.context() as patch:
            patch.setattr(library_fixture, "acme_unit", lambda: resolved)
            patch.setattr(unit_fixture, "Stub", Replay)
            actual = library_fixture.saved_acme(tmp_path / "replay" / folder.name)
        for task in ('1', '2'):
            for dim in ('description', 'delegation', 'diligence'):
                assert actual[task]['levels'][dim] == expected[task]['levels'][dim]
                assert actual[task]['statuses'][dim] == expected[task]['statuses'][dim]
        assert len(requests) == 8  # Four initial judge replies per task; no repair or live call.
        assert len(step_tiers(resolved.rubric)) == (28 if folder == source_bundle else 25)
        if folder == output:
            for task in ('1', '2'):
                assert set(actual[task]['statuses']['discernment']) == {
                    'dis_1', 'dis_2', 'dis_3', 'dis_4', 'dis_12', 'dis_14'}
        replayed.append((actual, requests, replies))
    removed_items = {"des_3", "des_11"}
    removed_fields = {"des_new_content", "des_steps"}
    legacy_replies = [answer for dim, answer in replayed[0][2] if dim == "description"]
    assert len(legacy_replies) == 2
    assert all(removed_fields <= answer.keys() for answer in legacy_replies)
    legacy = compiled(unit_at(source_bundle))
    entries, snapshot = load_entries(), load_snapshot()
    owned_sections = {
        item: [selected_bytes(legacy.rubric, piece["section"]).decode("utf-8")
               for piece in snapshot["layout"]["description"]
               if piece["kind"] == "section" and piece["owners"]
               and set(piece["owners"]) <= set(entries[item]["judge_sources"])]
        for item in removed_items
    }
    assert all(owned_sections.values())
    descriptions = [[request["messages"][0]["content"] for request in row[1]
                     if request["response_format"]["json_schema"]["name"] == "description_steps"]
                    for row in replayed]
    assert len(descriptions[0]) == len(descriptions[1]) == 2
    for old_prompt, new_prompt in zip(*descriptions, strict=True):
        for pieces in owned_sections.values():
            assert all(piece in old_prompt and piece not in new_prompt for piece in pieces)
        for fragment in ("des_new_content (item 3)", "des_steps (item 11)"):
            assert fragment in old_prompt
            assert fragment not in new_prompt
    for request in replayed[1][1]:
        if request['response_format']['json_schema']['name'] == 'discernment_steps':
            continue
        schema = request["response_format"]["json_schema"]["schema"]
        assert not removed_fields.intersection(schema["properties"])
        assert not removed_fields.intersection(schema["required"])
        enum = schema["properties"]["cannot_assess_items"]["items"]["properties"]["item"]["enum"]
        assert not removed_items.intersection(enum)
    assert all(not removed_fields.intersection(answer) for _, answer in replayed[1][2])


def test_parent_exclusion_removes_its_gates(source_bundle, tmp_path):
    unit = unit_at(source_bundle)
    path = source_bundle / "scoring" / unit["rubric"]
    rubric = json.loads(path.read_bytes())
    rubric["exclude_items"].append("dil_4")
    path.write_text(json.dumps(rubric), encoding="utf-8")
    output = tmp_path / "output"
    assert build.main([str(source_bundle), str(output), LABEL]) == 0
    unit = unit_at(output)
    selection = json.loads(unit["files"][unit["rubric"]])["library"]["items"]
    assert set(selection) == set(load_snapshot("s3")["items"]) - {"des_3", "des_11", "dil_4", "dil_5", "dil_10"}
    assert not {"dil_5", "dil_10"} & {row["id"] for row in compiled(unit).rubric.specification["gates"]}


@pytest.mark.parametrize("case,code", [
    ("library", "build_library_source_already_library"),
    ("library_s3", "build_library_source_already_library"),
    ("output", "build_library_output_exists"),
    ("version", "build_library_version_unchanged"),
    ("manifest", "build_library_source_not_bundle"),
    ("unit", "build_library_source_not_bundle"),
    ("output_inside_source", "build_library_output_inside_source"),
    ("source_inside_output", "build_library_output_inside_source"),
    ("resolved_output_inside_source", "build_library_output_inside_source"),
    ("missing_parent", "build_library_input_invalid:FileNotFoundError"),
])
def test_early_refusals_write_nothing(source_bundle, tmp_path, capsys, monkeypatch, case, code):
    source = source_bundle
    metadata = yaml.safe_load((source / "scoring/unit.yaml").read_bytes())
    output = tmp_path / "output"
    label = LABEL
    if case == "library_s3":
        source = tmp_path / 's3-source'
        assert build.main([str(source_bundle), str(source), 'acme_hr_v9']) == 0
        capsys.readouterr()
    elif case == "library":
        path = source / "scoring" / metadata["rubric"]
        rubric = json.loads(path.read_bytes())
        rubric["library"] = None  # A malformed choice refuses; s1 and s2 choices can upgrade.
        path.write_text(json.dumps(rubric), encoding="utf-8")
    elif case == "output":
        output.mkdir()
        (output / "keep").write_bytes(b"unchanged\r\n")
    elif case == "version":
        label = metadata["version_label"]
    elif case in ("manifest", "unit"):
        (source / ("manifest.yaml" if case == "manifest" else "scoring/unit.yaml")).unlink()
    elif case == "output_inside_source":
        output = source / "scoring/nested"
    elif case == "source_inside_output":
        output = tmp_path
    elif case == "resolved_output_inside_source":
        alias = tmp_path / "alias"
        alias.symlink_to(source, target_is_directory=True)
        output = alias / "scoring/nested"
    else:
        output = tmp_path / "missing/output"
    before = folder_bytes(tmp_path)
    directories = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*") if path.is_dir())
    with monkeypatch.context() as patch:
        if case in ("output_inside_source", "source_inside_output", "resolved_output_inside_source"):
            read_bytes = Path.read_bytes

            def no_unit_read(path):
                assert not path.resolve().is_relative_to((source / "scoring").resolve())
                return read_bytes(path)

            patch.setattr(Path, "read_bytes", no_unit_read)
        assert build.main([str(source), str(output), label]) == 1
    assert capsys.readouterr() == ("", code + "\n")
    assert folder_bytes(tmp_path) == before
    assert sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*") if path.is_dir()) == directories


@pytest.mark.parametrize("case,code", [
    ("engine", "build_library_engine_invalid:unit_item_tier_mismatch"),
    ("bundle", "build_library_bundle_invalid:scoring_primary_source_label_mismatch"),
])
def test_validation_refusals_write_nothing(source_bundle, tmp_path, capsys, case, code):
    unit = unit_at(source_bundle)
    if case == "engine":
        resolved = compiled(unit)
        tiers = {item: dict(row) for item, row in resolved.rubric.tiers.items()}
        tiers["des_2"]["tier"] = "easy"
        raw = json.dumps(tiers).encode()
        rubric = json.loads(unit["files"][unit["rubric"]])
        rubric["tiers"] = dict(file="scenario/tiers.json", block="document", sha256=sha(raw))
        binding = json.loads(unit["files"][unit["binding"]])
        binding["tier_source"]["sha256"] = sha(raw)
        scoring = source_bundle / "scoring"
        (scoring / "scenario/tiers.json").write_bytes(raw)
        (scoring / unit["rubric"]).write_text(json.dumps(rubric), encoding="utf-8")
        (scoring / unit["binding"]).write_text(json.dumps(binding), encoding="utf-8")
        metadata = yaml.safe_load((scoring / "unit.yaml").read_bytes())
        metadata["tiers"] = "scenario/tiers.json"
        (scoring / "unit.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")
    else:
        path = source_bundle / "manifest.yaml"
        manifest = yaml.safe_load(path.read_bytes())
        manifest["flow_config"]["primary_source_label"] = brief_material()["id"]
        path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
    compiled(unit_at(source_bundle))  # The source compiles; the built unit or its real bundle must refuse.
    before = folder_bytes(tmp_path)
    directories = sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*") if path.is_dir())
    assert build.main([str(source_bundle), str(tmp_path / "output"), LABEL]) == 1
    assert capsys.readouterr() == ("", code + "\n")
    assert folder_bytes(tmp_path) == before
    assert sorted(path.relative_to(tmp_path) for path in tmp_path.rglob("*") if path.is_dir()) == directories



def test_default_build_repins_from_the_engine_and_selects_s3(source_bundle, tmp_path, capsys):
    before = folder_bytes(source_bundle)
    output = tmp_path / "s3"
    assert build.main([str(source_bundle), str(output), LABEL]) == 0
    unit = unit_at(output)
    rubric = json.loads(unit["files"][unit["rubric"]])
    assert rubric["base"]["file"].endswith("/study1-draft11.json")
    assert rubric["candidates_contract"]["rows"]["file"].endswith("/discernment-d15-rows.schema.json")
    selection = rubric["library"]
    assert selection["snapshot"]["file"].endswith("/s3.json")
    assert 'dis_14' in selection['items']
    assert not {'dis_8','dis_9','dis_10','dis_13'} & selection['items'].keys()
    compiled(unit)
    assert scenario_check.check(SimpleNamespace(dir=output))["ok"] is True
    assert folder_bytes(source_bundle) == before
    assert capsys.readouterr() == (unit_sha256(unit) + "\n", "")


def test_removed_engine_option_refuses_without_writes(source_bundle, tmp_path, capsys):
    before = folder_bytes(tmp_path)
    with pytest.raises(SystemExit) as raised:
        build.main([str(source_bundle), str(tmp_path / "out"), LABEL,
                    "--engine", "study1-draft13-l630.json"])
    assert raised.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "unrecognized arguments: --engine" in captured.err
    assert folder_bytes(tmp_path) == before
