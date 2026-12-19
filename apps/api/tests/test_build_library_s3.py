"""Convert public Acme v8 and Recovery Day bundle shapes onto the fixed six-item snapshot."""

import importlib
import json
from types import SimpleNamespace

import pytest
import yaml
from aiw_scoring.engine_api import compile_unit
from aiw_scoring.library import load_snapshot, sha

from scripts import aiw_ops  # noqa: F401
from scripts import build_library_unit as build
from scripts.build_recovery_day_unit import recovery_day_unit
from aiw_ops_lib import scenario_bundles, scenario_check
from family_unit import SOURCE_LABEL, brief_material, unit_flow_config
from test_build_library_unit import FIXTURES, folder_bytes, source_bundle, unit_at

__all__ = ["source_bundle"]


@pytest.mark.parametrize('source_snapshot', ['s1', 's2'])
def test_public_acme_v8_library_shape_upgrades_without_changing_source(
        source_bundle, tmp_path, monkeypatch, source_snapshot):
    monkeypatch.syspath_prepend(str(FIXTURES.parent))
    source = importlib.import_module('l630_fixture').acme_v8_files(source_snapshot)
    path = source_bundle / 'scoring'
    for name, text in source.items():
        (path / name).write_bytes(text.encode())
    metadata = yaml.safe_load((path / 'unit.yaml').read_bytes())
    metadata['version_label'] = 'acme_hr_v8'
    (path / 'unit.yaml').write_text(yaml.safe_dump(metadata))
    before = folder_bytes(source_bundle)
    output = tmp_path / 's3'
    assert build.main([str(source_bundle), str(output), 'acme_hr_v9']) == 0
    unit = unit_at(output)
    data = json.loads(unit['files'][unit['rubric']])
    assert data['revision'] == 'acme_ferry_1'
    binding = json.loads(unit['files'][unit['binding']])
    assert binding['rubric_revision'] == binding['tier_source']['revision'] == 'acme_ferry_1'
    assert data['library']['snapshot']['file'].endswith('/s3.json')
    assert set(data['library']['items']) == set(load_snapshot('s3')['items']) - {'des_3','des_11','del_5'}
    assert scenario_check.check(SimpleNamespace(dir=output))['ok'] is True
    assert folder_bytes(source_bundle) == before


@pytest.mark.parametrize('label', ['recovery_day_v1', 'recovery_day_v2', 'recovery_day_v3'])
def test_public_recovery_day_bundle_gets_s3_and_passes_publication(source_bundle, tmp_path, label):
    bundle = scenario_bundles.read_folder(source_bundle)
    unit = recovery_day_unit(label)
    resolved = compile_unit(unit['files'], unit['rubric'], unit['binding'])
    for task, rows in enumerate(bundle['materials'].values(), 1):
        for index, source in enumerate(resolved.facts[task]['sources']):
            row = brief_material()
            row.update(id=f'recovery_{index}', title=source['title'], file=f'inputs/recovery_{index}.md')
            row['metadata']['path'] = source['title']
            rows.append(row)
    bundle['scoring'] = unit
    bundle['manifest']['flow_config'] = unit_flow_config(bundle['manifest']['flow_config'], unit)
    bundle['manifest']['flow_config']['primary_source_label'] = SOURCE_LABEL
    source = tmp_path / 'recovery'
    for name, text in scenario_bundles._render(bundle).items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    before = folder_bytes(source)
    assert scenario_check.check(SimpleNamespace(dir=source))['ok'] is True
    output = tmp_path / 'recovery-s3'
    assert build.main([str(source), str(output), 'recovery_library_v1']) == 0
    selected = unit_at(output)
    compiled = compile_unit(selected['files'], selected['rubric'], selected['binding'])
    assert compiled.binding_id == 'recovery_day'
    assert compiled.rubric.specification['revision'] == 'draft_15'
    assert compiled.binding.specification['rubric_revision'] == 'draft_15'
    assert compiled.binding.specification['tier_source']['revision'] == 'draft_15'
    assert scenario_check.check(SimpleNamespace(dir=output))['ok'] is True
    assert {sha(json.dumps(compiled.facts[task], sort_keys=True).encode()) for task in (1,2)} == {
        sha(json.dumps(resolved.facts[task], sort_keys=True).encode()) for task in (1,2)}
    assert folder_bytes(source) == before


@pytest.mark.parametrize("name", ["generator-smoke", "html-formats-demo", "deck-smoke", "ai-fluency-recovery-day-v3"])
def test_public_example_upgrades_to_local_library_unit(tmp_path, name):
    from scenario_bundle_fixtures import SMOKE

    source = SMOKE.parent / name
    before = folder_bytes(source)
    output = tmp_path / "library"
    assert build.main([str(source), str(output), "upgraded_smoke_v1"]) == 0
    unit = unit_at(output)
    assert unit["rubric"].startswith("scenario/")
    assert json.loads(unit["files"][unit["rubric"]])["library"]["snapshot"]["file"].endswith("/s3.json")
    assert scenario_check.check(SimpleNamespace(dir=output))["ok"] is True
    assert folder_bytes(source) == before
