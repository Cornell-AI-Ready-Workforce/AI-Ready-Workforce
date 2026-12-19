"""`aiw_ops scenarios check DIR` runs the import's own build on a folder, with no database, API or credentials."""
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from sqlalchemy.engine import Engine

from scripts import aiw_ops
from aiw_ops_lib import core, scenario_bundles, scenario_check
from scenario_bundle_fixtures import SMOKE, bundle_library
from test_aiw_ops_scenarios import ops
from test_aiw_ops_script import config_dir, keychain

__all__ = ['bundle_library', 'config_dir', 'keychain', 'ops']

DECK = SMOKE.parent / 'deck-smoke'


def add_unknown_flow_key(folder: Path, *, attempt: bool = False) -> None:
    path = folder / 'manifest.yaml'
    manifest = yaml.safe_load(path.read_text(encoding='utf-8'))
    flow = manifest['flow_config']
    (flow['attempts'][0] if attempt else flow)['scoring_mode'] = 'moves_v2'
    path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding='utf-8')


@pytest.mark.parametrize('database_url', [None, '', 'postgresql+psycopg://invalid:invalid@127.0.0.1:1/invalid'])
@pytest.mark.parametrize('refused', [False, True], ids=['return', 'exception'])
def test_check_restores_the_database_url(monkeypatch, tmp_path, database_url, refused):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    if refused:
        add_unknown_flow_key(folder)
    if database_url is None:
        monkeypatch.delenv('AIW_DATABASE_URL', raising=False)
    else:
        monkeypatch.setenv('AIW_DATABASE_URL', database_url)

    if refused:
        with pytest.raises(core.OpsError, match='flow_config has unknown keys'):
            scenario_check.check(SimpleNamespace(dir=folder))
    else:
        assert scenario_check.check(SimpleNamespace(dir=folder))['ok'] is True

    restored_database_url = os.environ.get('AIW_DATABASE_URL')
    assert restored_database_url == database_url


def test_check_builds_the_examples_with_sockets_and_database_connects_denied(monkeypatch, capsys):
    attempts = []

    def deny(*args, **kwargs):
        attempts.append(args)
        raise OSError('network and database access are denied in this test')

    for owner, name in ((socket.socket, 'connect'), (socket.socket, 'connect_ex'), (socket, 'create_connection'),
                        (Engine, 'connect'), (Engine, 'raw_connection')):
        monkeypatch.setattr(owner, name, deny)

    def no_client(**kwargs):
        raise AssertionError('scenarios check opened an API client')

    for folder, materials in ((SMOKE, {'attempt_1': 7}), (DECK, {'attempt_1': 4}),
                              (SMOKE.parent / 'html-formats-demo', {'attempt_1': 7})):
        assert aiw_ops.main(['--format', 'json', 'scenarios', 'check', str(folder)], client_factory=no_client) == 0
        result = json.loads(capsys.readouterr().out)
        assert (result['ok'], result['status'], result['dir']) == (True, 'published', str(folder))
        assert result['digest'] == scenario_bundles.digest(scenario_bundles.read_folder(folder))
        assert {key: attempt['materials'] for key, attempt in result['attempts'].items()} == materials
    assert attempts == []


def test_check_and_the_import_dry_run_refuse_with_the_same_code(ops, tmp_path):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    add_unknown_flow_key(folder)

    code, _, checked = ops('scenarios', 'check', folder)
    assert code == core.INPUT, checked
    code, _, planned = ops('scenarios', 'import', folder, '--slug', 'cli-smoke', '--available-to', 'all')
    assert code == core.INPUT, planned
    for error in (checked, planned):
        assert (error['status'], error['error_code']) == (422, 'bundle_invalid')
        assert 'flow_config has unknown keys: scoring_mode; known keys: ' in error['detail']
    assert not (folder / scenario_bundles.STATE).exists()


def test_the_cli_process_checks_without_a_database_api_or_credentials(tmp_path):
    env = {**os.environ, 'AIW_DATABASE_URL': 'postgresql+psycopg://invalid:invalid@127.0.0.1:1/invalid',
           'AIW_OPS_BASE_URL': 'http://127.0.0.1:1', 'AIW_OPS_CONFIG_DIR': str(tmp_path / 'config')}
    command = [sys.executable, aiw_ops.__file__, '--format', 'json', 'scenarios', 'check']

    passed = subprocess.run([*command, str(DECK)], env=env, capture_output=True, text=True, timeout=120)
    assert passed.returncode == 0, passed.stdout + passed.stderr
    assert json.loads(passed.stdout)['digest'] == scenario_bundles.digest(scenario_bundles.read_folder(DECK))

    folder = tmp_path / 'deck'
    shutil.copytree(DECK, folder)
    add_unknown_flow_key(folder, attempt=True)
    refused = subprocess.run([*command, str(folder)], env=env, capture_output=True, text=True, timeout=120)
    assert refused.returncode == core.INPUT, refused.stdout + refused.stderr
    error = json.loads(refused.stderr.splitlines()[-1])
    assert (error['status'], error['error_code']) == (422, 'bundle_invalid')
    assert error['detail'].startswith(f'Import refuses {folder}: "flow_config attempts[0] has unknown keys: scoring_mode;')


@pytest.mark.parametrize('marker', [{'presentation_type': 'document'}, {'content_mode': 'deck_html_v1'}])
def test_check_refuses_retired_formats_before_import(tmp_path, marker):
    folder = tmp_path / 'pack'
    shutil.copytree(SMOKE, folder)
    source = folder / 'materials/attempt_1/inputs/refund_policy.md'
    path = source.with_suffix('.md.metadata.yaml')
    metadata = yaml.safe_load(path.read_text())
    if marker.get('content_mode') == 'deck_html_v1':
        from html_format_helpers import API_ROOT
        shutil.copyfile(API_ROOT / 'fixtures/deck_v1/sample.html', source)
        metadata['artifact_type'] = 'html'
    path.write_text(yaml.safe_dump({**metadata, **marker}))
    with pytest.raises(core.OpsError, match='format_retired:.*refund_policy.md'):
        scenario_check.check(SimpleNamespace(dir=folder))
