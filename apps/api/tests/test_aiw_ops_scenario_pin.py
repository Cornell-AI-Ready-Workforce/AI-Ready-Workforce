"""Offline repairs of the scoring pins in a scenario folder."""

import json
import shutil

import pytest
import yaml

from scripts import aiw_ops
from aiw_ops_lib import core
from scenario_bundle_fixtures import SMOKE
from test_aiw_ops_scenarios import snapshot


@pytest.fixture
def folder(tmp_path):
    return shutil.copytree(SMOKE, tmp_path / 'bundle')


def pin(folder, *options):
    def refuse_client(**kwargs):
        pytest.fail('pin opened an HTTP client')

    return aiw_ops.main(['--format', 'json', 'scenarios', 'pin', str(folder), *options],
                        client_factory=refuse_client)


def test_pin_restores_the_four_hashes_and_leaves_an_unchanged_bundle_alone(folder, capsys):
    original = snapshot(folder)
    binding = folder / 'scoring/scenario/generator_smoke-binding.json'
    row = json.loads(binding.read_text())['facts'][0]
    manifest = folder / 'manifest.yaml'
    reference = yaml.safe_load(manifest.read_text())['flow_config']['scoring_binding']
    for path, hashes in [(binding, (row['approved']['sha256'], row['effective_sha256'])),
                         (manifest, (reference['binding_sha256'], reference['facts_sha256']))]:
        text = path.read_text()
        for value in hashes:
            text = text.replace(value, '0' * 64)
        path.write_text(text)

    assert pin(folder) == 0
    assert snapshot(folder) == original
    capsys.readouterr()
    assert pin(folder) == 0
    assert json.loads(capsys.readouterr().out)['changed'] == []
    assert snapshot(folder) == original


def test_pin_applies_a_new_label_after_an_edit_and_passes_check(folder):
    facts = folder / 'scoring/scenario/generator_smoke-facts-task1.json'
    facts.write_text(facts.read_text() + '\n')
    assert pin(folder, '--label', 'generator_smoke_v3') == 0
    unit = yaml.safe_load((folder / 'scoring/unit.yaml').read_text())
    assert unit['version_label'] == 'generator_smoke_v3'
    assert aiw_ops.main(['scenarios', 'check', str(folder)]) == 0


@pytest.mark.parametrize(('content', 'reason'), [('{"', 'facts_json_invalid'), ('{"task":2}', 'facts_task_mismatch')])
def test_pin_refuses_broken_facts_before_writing_any_file(folder, capsys, content, reason):
    facts = folder / 'scoring/scenario/generator_smoke-facts-task1.json'
    facts.write_text(content)
    before = snapshot(folder)
    assert pin(folder, '--label', 'generator_smoke_v3') == core.INPUT
    assert reason in json.loads(capsys.readouterr().err)['detail']
    assert snapshot(folder) == before


def test_pin_names_a_broken_nested_facts_value_without_writing(folder, capsys):
    path = folder / 'scoring/scenario/generator_smoke-facts-task1.json'
    sheet = json.loads(path.read_text())
    sheet['things_that_matter'] = None
    path.write_text(json.dumps(sheet))
    before = snapshot(folder)
    assert pin(folder) == core.INPUT
    assert 'facts' in json.loads(capsys.readouterr().err)['detail']
    assert snapshot(folder) == before


def test_pin_preserves_quoted_manifest_values_and_rejects_an_invalid_label(folder, capsys):
    path = folder / 'manifest.yaml'
    path.write_text(json.dumps(yaml.safe_load(path.read_text()), indent=2))
    original = snapshot(folder)
    assert pin(folder) == 0
    assert snapshot(folder) == original
    capsys.readouterr()
    assert pin(folder, '--label', 'invalid') == core.INPUT
    assert 'version_label' in json.loads(capsys.readouterr().err)['detail']
    assert snapshot(folder) == original
