import json
import subprocess
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from scripts import aiw_ops
from aiw_ops_lib import core, keychain
from tests.aiw_ops_fakes import install_fake_keychain

LOCAL = 'http://127.0.0.1:8881'
KEY_ID = '22222222-2222-2222-2222-222222222222'
KEY = 'aiw_opk_' + 'K' * 43  # built at runtime so the secret scanner never sees a key literal
ITEM = (keychain.SERVICE, LOCAL)
SESSION = {'subject': 'operator@cornell.edu', 'actor_type': 'platform_operator'}
REAL_SECURITY = keychain.security  # captured before the autouse fake replaces it
CREATED = {'id': KEY_ID, 'label': 'ci', 'subject': 'operator@cornell.edu', 'created_at': '2026-11-02T12:00:00Z',
           'last_used_at': None, 'revoked_at': None, 'revoked_by': None}


@pytest.fixture(autouse=True)
def fake(monkeypatch, tmp_path):
    monkeypatch.setenv('AIW_OPS_CONFIG_DIR', str(tmp_path / 'config'))
    monkeypatch.delenv('AIW_OPS_BASE_URL', raising=False)
    core.save_token('local', LOCAL, 'operator@cornell.edu', {
        'access_token': 'cached-token', 'expires_at': (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})
    return install_fake_keychain(monkeypatch)


def api(routes: dict):
    """Answer (method, path) from routes; an unexpected request fails the test."""
    def handler(request):
        key = (request.method, request.url.path)
        assert key in routes, f'unexpected request {key}'
        status, body = routes[key]
        return httpx.Response(status, json=body)
    return handler


def run(argv, handler, capsys):
    seen = []

    def factory(base_url, headers=None, timeout=None):
        def record(request):
            seen.append(request)
            return handler(request)
        return httpx.Client(base_url=base_url, headers=headers, transport=httpx.MockTransport(record))

    code = aiw_ops.main(['--env', 'local', '--format', 'json', *argv], client_factory=factory)
    out, err = capsys.readouterr()
    assert KEY not in out + err
    return code, (json.loads(out) if out.strip() else None), (json.loads(err.splitlines()[-1]) if err.strip() else None), seen


def test_create_stores_the_key_through_stdin_and_never_prints_it(fake, capsys):
    routes = {('POST', '/v1/operator/api-keys'): (201, {**CREATED, 'key': KEY})}

    code, out, _, seen = run(['token', 'create', '--label', 'ci', '--yes'], api(routes), capsys)

    assert code == 0
    assert out == {**CREATED, 'keychain_item': {'service': keychain.SERVICE, 'account': LOCAL}}
    assert fake.items[ITEM] == f'{KEY_ID}:{KEY}'
    assert fake.commands == ['find-generic-password', 'add-generic-password', 'find-generic-password']
    assert [r.headers['Authorization'] for r in seen] == ['Bearer cached-token']
    assert json.loads(seen[0].content) == {'label': 'ci'}


def test_create_without_yes_prints_the_plan_and_sends_nothing(fake, capsys):
    code, out, _, seen = run(['token', 'create', '--label', 'ci'], api({}), capsys)

    assert code == core.CONFIRM
    assert out['changes']['keychain_item'] == {'service': keychain.SERVICE, 'account': LOCAL}
    assert seen == [] and fake.items == {}


def test_create_refuses_off_macos_before_any_request(monkeypatch, capsys):
    fake = install_fake_keychain(monkeypatch, available=False)

    code, _, err, seen = run(['token', 'create', '--label', 'ci', '--yes'], api({}), capsys)

    assert code == core.INPUT and 'macOS Keychain' in err['detail'] and 'login' in err['remediation']
    assert seen == [] and fake.commands == []


def test_create_refuses_when_the_origin_already_holds_a_key(fake, capsys):
    fake.items[ITEM] = f'{KEY_ID}:{KEY}'

    code, _, err, seen = run(['token', 'create', '--label', 'ci', '--yes'], api({}), capsys)

    assert code == core.INPUT and f'token revoke {KEY_ID} --yes' in err['remediation']
    assert seen == []


@pytest.mark.parametrize(('revoke_status', 'revoked'), [(200, True), (500, False)])
def test_create_undoes_a_key_the_keychain_did_not_keep(fake, capsys, revoke_status, revoked):
    fake.drop_writes = True
    routes = {('POST', '/v1/operator/api-keys'): (201, {**CREATED, 'key': KEY}),
              ('POST', f'/v1/operator/api-keys/{KEY_ID}/revoke'): (revoke_status, CREATED)}

    code, _, err, seen = run(['token', 'create', '--label', 'ci', '--yes'], api(routes), capsys)

    assert code == core.GENERAL and KEY_ID in err['detail']
    assert seen[-1].url.path == f'/v1/operator/api-keys/{KEY_ID}/revoke'
    if revoked:
        assert f'Key {KEY_ID} is revoked.' in err['detail'] and 'remediation' not in err
    else:
        assert 'Revoking key' in err['detail']
        assert err['remediation'] == f'Revoke it now: {core.PROGRAM} --env local token revoke {KEY_ID} --yes'


@pytest.mark.parametrize('api_status', [200, 409])
def test_revoke_deletes_the_matching_keychain_item(fake, capsys, api_status):
    fake.items[ITEM] = f'{KEY_ID}:{KEY}'
    routes = {('POST', f'/v1/operator/api-keys/{KEY_ID}/revoke'): (api_status, {**CREATED, 'detail': 'x'})}

    code, out, _, seen = run(['token', 'revoke', KEY_ID, '--yes'], api(routes), capsys)

    assert code == 0 and out['keychain_item_deleted'] is True and fake.items == {}
    assert seen[0].headers['Authorization'] == 'Bearer cached-token'


def test_revoke_reports_a_failed_local_deletion_with_the_manual_command(fake, capsys):
    fake.items[ITEM] = f'{KEY_ID}:{KEY}'
    fake.exit_codes['delete-generic-password'] = 51
    routes = {('POST', f'/v1/operator/api-keys/{KEY_ID}/revoke'): (200, CREATED)}

    code, _, err, _ = run(['token', 'revoke', KEY_ID, '--yes'], api(routes), capsys)

    assert code == core.GENERAL and f'Key {KEY_ID} is revoked' in err['detail']
    assert err['remediation'] == f'Delete the item by hand: /usr/bin/security delete-generic-password -s {keychain.SERVICE} -a {LOCAL}'


def test_stored_key_is_sent_first_and_whoami_names_the_credential(fake, capsys):
    fake.items[ITEM] = f'{KEY_ID}:{KEY}'
    routes = {('GET', '/v1/operator/session'): (200, SESSION)}

    code, out, _, seen = run(['whoami'], api(routes), capsys)
    assert code == 0 and out == {**SESSION, 'credential': 'api_key', 'api_key_id': KEY_ID}
    assert seen[0].headers['Authorization'] == f'Bearer {KEY}'

    code, out, _, seen = run(['whoami', '--use-login'], api(routes), capsys)
    assert code == 0 and out['credential'] == 'login'
    assert seen[0].headers['Authorization'] == 'Bearer cached-token'


@pytest.mark.parametrize(('override', 'sends_key'), [
    ('https://elsewhere.example', False),
    ('http://127.0.0.1:8882', False),
    ('HTTP://127.0.0.1:8881/', True),
])
def test_stored_key_is_sent_only_to_its_origin(fake, capsys, monkeypatch, override, sends_key):
    fake.items[ITEM] = f'{KEY_ID}:{KEY}'
    monkeypatch.setenv('AIW_OPS_BASE_URL', override)
    core.save_token('local', override, 'operator@cornell.edu', {
        'access_token': 'cached-token', 'expires_at': (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()})

    code, _, _, seen = run(['whoami'], api({('GET', '/v1/operator/session'): (200, SESSION)}), capsys)

    assert code == 0
    assert (seen[0].headers['Authorization'] == f'Bearer {KEY}') is sends_key


def test_origin_drops_default_ports_and_case():
    assert keychain.origin('HTTPS://API.Example:443/v1') == 'https://api.example'
    assert keychain.origin('http://[::1]:8881') == 'http://[::1]:8881'


@pytest.mark.parametrize(('stored', 'exit_code', 'hint'), [
    (f'{KEY_ID}:{KEY}', 51, '--use-login'),
    ('not-a-key', None, 'delete-generic-password'),
], ids=['locked', 'malformed'])
def test_unreadable_keychain_item_stops_without_falling_back(fake, capsys, stored, exit_code, hint):
    fake.items[ITEM] = stored
    if exit_code:
        fake.exit_codes['find-generic-password'] = exit_code

    code, _, err, seen = run(['whoami'], api({}), capsys)

    assert code == core.AUTH and hint in err['remediation'] and 'not-a-key' not in json.dumps(err)
    assert seen == []


@pytest.mark.parametrize(('status', 'hint'), [(401, f'token revoke {KEY_ID} --yes'), (403, '--use-login')])
def test_refused_key_names_its_id_and_is_not_retried(fake, capsys, status, hint):
    fake.items[ITEM] = f'{KEY_ID}:{KEY}'

    code, _, err, seen = run(['whoami'], api({('GET', '/v1/operator/session'): (status, {'detail': 'no'})}), capsys)

    assert code == core.AUTH and KEY_ID in err['detail'] and hint in err['remediation']
    assert len(seen) == 1


@pytest.mark.parametrize('argv', [
    ['call', 'create-operator-api-key', '-f', 'label=ci', '--yes'],
    ['call', 'list-operator-api-keys'],
    ['call', 'revoke-operator-api-key', KEY_ID, '--yes'],
])
def test_call_refuses_key_management(fake, capsys, argv):
    code, _, err, seen = run(argv, api({}), capsys)

    assert code == core.INPUT and 'token create|list|revoke' in err['remediation']
    assert seen == [] and fake.commands == []


def test_login_asks_for_a_24_hour_token(monkeypatch, capsys):
    monkeypatch.setattr(aiw_ops.getpass, 'getpass', lambda _prompt: 'operator-password-test')
    token = {'access_token': 'fresh', 'expires_at': '2099-01-01T00:00:00+00:00'}

    code, _, _, seen = run(['login', '--email', 'operator@cornell.edu'],
                           api({('POST', '/v1/auth/operator-token'): (201, token)}), capsys)

    assert code == 0 and json.loads(seen[0].content)['expires_in_seconds'] == 86_400



def fake_run(monkeypatch, failures):
    """Run the real keychain.security over a fake subprocess.run that raises per security(1) subcommand."""
    calls = []

    def run_security(argv, *, input=None, **_kwargs):
        calls.append((argv, input))
        if argv[1] in failures:
            raise failures[argv[1]]
        return subprocess.CompletedProcess(argv, keychain.ITEM_NOT_FOUND, '', '')

    monkeypatch.setattr(keychain, 'security', REAL_SECURITY)
    monkeypatch.setattr(keychain.subprocess, 'run', run_security)
    return calls


def test_keychain_timeouts_still_revoke_the_new_key(capsys, monkeypatch):
    # Worst case: the timed-out process captured the key; none of it may reach the output.
    calls = fake_run(monkeypatch, {
        '-i': subprocess.TimeoutExpired([keychain.SECURITY, '-i'], 60, output=KEY, stderr=KEY),
        'delete-generic-password': subprocess.TimeoutExpired([keychain.SECURITY, 'delete-generic-password'], 60),
    })
    routes = {('POST', '/v1/operator/api-keys'): (201, {**CREATED, 'key': KEY}),
              ('POST', f'/v1/operator/api-keys/{KEY_ID}/revoke'): (200, CREATED)}

    code, _, err, seen = run(['token', 'create', '--label', 'ci', '--yes'], api(routes), capsys)

    assert code == core.GENERAL
    assert [r.url.path for r in seen] == ['/v1/operator/api-keys', f'/v1/operator/api-keys/{KEY_ID}/revoke']
    assert 'did not finish within 60 seconds' in err['detail'] and f'Key {KEY_ID} is revoked.' in err['detail']
    assert keychain.manual_delete(LOCAL) in err['remediation']
    assert [argv[1] for argv, _ in calls] == ['find-generic-password', '-i', 'delete-generic-password']
    assert all(KEY not in arg for argv, _ in calls for arg in argv)
    assert KEY in calls[1][1]  # the key travels only through stdin


@pytest.mark.parametrize('argv', [['whoami'], ['token', 'create', '--label', 'ci', '--yes']], ids=['whoami', 'create'])
def test_keychain_launch_failure_stops_before_any_request(capsys, monkeypatch, argv):
    fake_run(monkeypatch, {'find-generic-password': FileNotFoundError(2, 'No such file or directory', keychain.SECURITY)})

    code, _, err, seen = run(argv, api({}), capsys)

    assert code == core.AUTH and 'could not start (FileNotFoundError)' in err['detail']
    assert '--use-login' in err['remediation'] and seen == []


def test_keychain_launch_failure_never_blocks_server_revocation(capsys, monkeypatch):
    missing = FileNotFoundError(2, 'No such file or directory', keychain.SECURITY)
    fake_run(monkeypatch, {'find-generic-password': missing, 'delete-generic-password': missing})
    routes = {('POST', f'/v1/operator/api-keys/{KEY_ID}/revoke'): (200, CREATED)}

    code, _, err, seen = run(['token', 'revoke', KEY_ID, '--yes'], api(routes), capsys)

    assert [r.url.path for r in seen] == [f'/v1/operator/api-keys/{KEY_ID}/revoke']
    assert code == core.GENERAL and f'Key {KEY_ID} is revoked, but the Keychain cleanup failed' in err['detail']
    assert err['remediation'] == f'Delete the item by hand: {keychain.manual_delete(LOCAL)}'
