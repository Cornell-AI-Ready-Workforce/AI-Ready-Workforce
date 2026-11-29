"""Operator commands use real local API behavior and show all moving runs."""
import yaml
from app.core.config import get_settings
from test_aiw_ops_scenarios import ops, bundle_library, config_dir, keychain
from scenario_bundle_fixtures import imported
from test_ws23_organizations import create_org

__all__ = ['ops', 'bundle_library', 'config_dir', 'keychain']


def test_cli_modes_push_plan_adopt_and_tryout(ops, client, operator_headers, tmp_path, monkeypatch):
    scenario = imported(client, operator_headers)
    org = create_org(client, operator_headers)
    code, first, _ = ops('assign', org['slug'], scenario, '--mode', 'follow_latest', '--yes')
    assert code == 0 and first['mode'] == 'follow_latest'
    code, listing, _ = ops('assignments', org['slug'])
    assert code == 0 and listing['items'][0]['source_version'] == 1
    folder = tmp_path / 'scenario'
    assert ops('scenarios', 'pull', scenario, '--dir', folder)[0] == 0
    manifest = yaml.safe_load((folder / 'manifest.yaml').read_text())
    manifest['authored_content']['attempts']['attempt_1']['variants'][0]['prompt'] += ' Identify a next step.'
    (folder / 'manifest.yaml').write_text(yaml.safe_dump(manifest))
    code, planned, _ = ops('scenarios', 'push', folder)
    assert code == 4 and planned['changes']['follow_latest'][0]['run_id'] == first['run_id']
    assert ops('scenarios', 'push', folder, '--yes')[0] == 0
    _, active, _ = ops('assignments', org['slug'])
    row = active['items'][0]
    assert ops('unassign', org['slug'], scenario, '--yes')[0] == 0
    args = ('adopt', org['slug'], scenario, '--family', row['task_family_id'], '--run', row['run_id'])
    code, plan, _ = ops(*args, '--dry-run')
    assert code == 0 and plan['differing_paths'] == []
    code, adopted, _ = ops(*args, '--yes')
    assert code == 0 and adopted['assignment']['mode'] == 'pinned'
    create_org(client, operator_headers, slug='tryout')
    monkeypatch.setattr(get_settings(), 'open_entry_org_slug', 'tryout')
    code, plan, _ = ops('tryout', 'set', scenario, '--dry-run')
    assert code == 0 and plan['dry_run'] and plan['run_id'] is None
    code, applied, _ = ops('tryout', 'set', scenario, '--yes')
    assert code == 0 and applied['mode'] == 'follow_latest'
    assert ops('tryout', 'set', scenario, '--yes')[1] == applied
    assert ops('tryout', 'show')[1] == applied
