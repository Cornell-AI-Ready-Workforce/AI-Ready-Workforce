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


def test_pin_updates_a_changed_local_overlay_and_passes_check(folder):
    path = folder / 'scoring/scenario/generator_smoke-facts-fields.json'
    overlay = json.loads(path.read_text())
    overlay['1']['material_gaps'].reverse()
    path.write_text(json.dumps(overlay))
    assert pin(folder) == 0
    assert aiw_ops.main(['scenarios', 'check', str(folder)]) == 0


def test_pin_names_a_binding_that_the_engine_refuses(folder, capsys):
    path = folder / 'scoring/scenario/generator_smoke-binding.json'
    binding = json.loads(path.read_text())
    del binding['schema_version']
    path.write_text(json.dumps(binding))
    assert pin(folder) == core.INPUT
    detail = json.loads(capsys.readouterr().err)['detail']
    assert 'binding_schema_invalid' in detail and str(path.relative_to(folder)) in detail


def test_pin_does_not_print_an_invalid_task(folder, capsys):
    path = folder / 'scoring/scenario/generator_smoke-binding.json'
    binding = json.loads(path.read_text())
    binding['facts'][0]['task'] = {'private': 'MARKER'}
    path.write_text(json.dumps(binding))
    assert pin(folder) == core.INPUT
    detail = json.loads(capsys.readouterr().err)['detail']
    assert str(path.relative_to(folder)) in detail and 'MARKER' not in detail


@pytest.mark.parametrize(('field', 'value'), [('task', 2), ('things_that_matter', None)])
def test_pin_names_the_facts_file_when_the_engine_gives_no_location(folder, capsys, field, value):
    path = folder / 'scoring/scenario/generator_smoke-facts-task1.json'
    path.write_text(json.dumps({**json.loads(path.read_text()), field: value}))
    assert pin(folder) == core.INPUT
    assert str(path.relative_to(folder)) in json.loads(capsys.readouterr().err)['detail']


@pytest.mark.parametrize('overlay', ['{}', '{"1": null}'])
def test_pin_names_an_overlay_without_the_task(folder, capsys, overlay):
    path = folder / 'scoring/scenario/generator_smoke-facts-fields.json'
    path.write_text(overlay)
    before = snapshot(folder)
    assert pin(folder) == core.INPUT
    assert str(path.relative_to(folder)) in json.loads(capsys.readouterr().err)['detail']
    assert snapshot(folder) == before


def test_pin_names_the_engine_refusal_location(folder, capsys):
    extra = folder / 'scoring/scenario/unreferenced.json'
    extra.write_text('{}')
    assert pin(folder) == core.INPUT
    detail = json.loads(capsys.readouterr().err)['detail']
    assert 'outside_pin_extra' in detail and 'scenario/unreferenced.json' in detail


def test_pin_preserves_each_changed_file_mode(folder):
    manifest = folder / 'manifest.yaml'
    metadata = folder / 'scoring/unit.yaml'
    binding = folder / 'scoring/scenario/generator_smoke-binding.json'
    facts = folder / 'scoring/scenario/generator_smoke-facts-task1.json'
    facts.write_text(facts.read_text() + '\n')
    modes = {manifest: 0o644, metadata: 0o640, binding: 0o660}
    for path, mode in modes.items():
        path.chmod(mode)
    assert pin(folder, '--label', 'generator_smoke_v3') == 0
    assert {path: path.stat().st_mode & 0o777 for path in modes} == modes


def test_pin_names_missing_facts_file(folder, capsys):
    path = folder / 'scoring/scenario/generator_smoke-facts-task1.json'
    path.unlink()
    assert pin(folder) == core.INPUT
    detail = json.loads(capsys.readouterr().err)['detail']
    assert 'facts_file_missing' in detail and str(path.relative_to(folder)) in detail


def test_pin_formats_nested_unit_locations(folder, capsys):
    path = folder / 'scoring/unit.yaml'
    path.write_text(path.read_text() + '\ndimensions: [invalid]\n')
    assert pin(folder) == core.INPUT
    assert 'invalid dimensions.0' in json.loads(capsys.readouterr().err)['detail']


def test_pin_keeps_single_quotes_around_a_changed_hash(folder):
    path = folder / 'manifest.yaml'
    text = path.read_text()
    value = yaml.safe_load(text)['flow_config']['scoring_binding']['facts_sha256']
    path.write_text(text.replace(value, "'" + '0' * 64 + "'"))
    assert pin(folder) == 0
    assert path.read_text() == text.replace(value, f"'{value}'")


def test_pin_accepts_unchanged_package_overlay(tmp_path):
    recovery = SMOKE.parent / 'ai-fluency-recovery-day-v3'
    target = shutil.copytree(recovery, tmp_path / 'recovery')
    before = snapshot(target)
    assert pin(target) == 0
    assert snapshot(target) == before


def test_pin_refuses_reserved_label_before_writing(folder, capsys):
    before = snapshot(folder)
    assert pin(folder, '--label', 'recovery_day_v3') == core.INPUT
    assert 'scoring_version_label_invalid' in json.loads(capsys.readouterr().err)['detail']
    assert snapshot(folder) == before


@pytest.mark.parametrize('scalar', ["'generator_smoke_v2'", '|-\n  generator_smoke_v2'])
def test_pin_preserves_label_quotes_and_following_key(folder, scalar):
    path = folder / 'scoring/unit.yaml'
    text = path.read_text().replace('generator_smoke_v2', scalar)
    path.write_text(text)
    assert pin(folder, '--label', 'generator_smoke_v3') == 0
    expected = text.replace('generator_smoke_v2', 'generator_smoke_v3')
    assert yaml.safe_load(path.read_bytes()) == yaml.safe_load(expected)
    if scalar.startswith("'"):
        assert path.read_bytes() == expected.encode()


def test_pin_preserves_key_after_block_hash(folder):
    path = folder / 'manifest.yaml'
    text = path.read_text()
    value = yaml.safe_load(text)['flow_config']['scoring_binding']['binding_sha256']
    path.write_text(text.replace(value, '|-\n      ' + '0' * 64))
    assert pin(folder) == 0
    assert yaml.safe_load(path.read_bytes()) == yaml.safe_load(text)


def test_pin_restores_originals_when_second_replace_fails(folder, monkeypatch):
    import os

    facts = folder / 'scoring/scenario/generator_smoke-facts-task1.json'
    facts.write_text(facts.read_text() + '\n')
    binding = folder / 'scoring/scenario/generator_smoke-binding.json'
    binding.chmod(0o640)
    before = snapshot(folder)
    replace = os.replace
    installed = []

    def fail_second(source, target):
        if target == folder / 'manifest.yaml':
            raise OSError(5, 'write failed')
        replace(source, target)
        installed.append(target)

    monkeypatch.setattr(os, 'replace', fail_second)
    assert pin(folder) == core.INPUT
    assert installed[0] == binding
    assert snapshot(folder) == before
    assert binding.stat().st_mode & 0o777 == 0o640


def test_pin_refuses_to_rewrite_package_hash(tmp_path, capsys):
    folder = shutil.copytree(SMOKE.parent / 'ai-fluency-recovery-day-v3', tmp_path / 'recovery')
    path = folder / 'scoring/scenario/study1-binding-d15.json'
    binding = json.loads(path.read_text())
    binding['overlay']['sha256'] = '0' * 64
    path.write_text(json.dumps(binding))
    before = snapshot(folder)
    assert pin(folder) == core.INPUT
    assert 'reference_hash_mismatch' in json.loads(capsys.readouterr().err)['detail']
    assert snapshot(folder) == before
