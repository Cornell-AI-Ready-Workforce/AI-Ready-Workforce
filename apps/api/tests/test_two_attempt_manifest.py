"""The e2e two-attempt copy of generator-smoke (apps/app/tests/support/two_attempt_manifest.py) binds Task 2."""
import json
import re
from pathlib import Path
from runpy import run_path

from scenario_bundle_fixtures import SMOKE
from scripts import aiw_ops
from scripts.seed_bundles import seed_bundle
from pipeline_test_client import _TestPipelineClient

ROOT = Path(__file__).resolve().parents[3]
derive = run_path(str(ROOT / 'apps/app/tests/support/two_attempt_manifest.py'))['derive']


def test_the_two_attempt_copy_passes_the_offline_check_with_a_renamed_task_2_sheet(tmp_path, capsys):
    folder = derive(tmp_path / 'two-attempt').parent

    def no_client(**kwargs):
        raise AssertionError('scenarios check opened an API client')

    assert aiw_ops.main(['--format', 'json', 'scenarios', 'check', str(folder)], client_factory=no_client) == 0
    result = json.loads(capsys.readouterr().out)
    assert (result['ok'], sorted(result['attempts'])) == (True, ['attempt_1', 'attempt_2'])
    sheet = (folder / 'scoring/scenario/generator_smoke-facts-task2.json').read_text(encoding='utf-8')
    assert json.loads(sheet)['task'] == 2
    assert set(re.findall(r'CS-\d+', sheet)) == {'CS-201', 'CS-202', 'CS-203'}


def test_the_two_attempt_copy_seeds_beside_generator_smoke(tmp_path, client, operator_headers, admin_headers):
    # The QA bootstrap seeds generator-smoke first; the copy's unit differs, so it carries its own label.
    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    smoke = seed_bundle(operator, SMOKE / 'manifest.yaml', 'tenant_a', admin=admin)
    copy = seed_bundle(operator, derive(tmp_path / 'generator-smoke-two-attempt'), 'tenant_a', admin=admin)
    assert smoke['scenario_slug'] == 'seed-generator-smoke'
    assert copy['scenario_slug'] != smoke['scenario_slug']
    assert copy['scenario_id'] != smoke['scenario_id']
    assert copy['task_family_id'] != smoke['task_family_id']
