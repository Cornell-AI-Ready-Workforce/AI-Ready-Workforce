"""A removal saves its exact private payload before a real call can use its hash."""

import hashlib
import json
from pathlib import Path

import httpx
import pytest

from test_aiw_ops_script import cli, config_dir, keychain  # noqa: F401
from aiw_ops_lib import core, keys

IDS = ['11111111-1111-1111-1111-111111111111', '22222222-2222-2222-2222-222222222222']
PAYLOAD = '{"score_results":[{"session_record":{"note":"synthetic-é"}}],"score_runs":[]}'
SHA = hashlib.sha256(PAYLOAD.encode('utf-8')).hexdigest()
PATH = '/v1/operator/organizations/org_1/score-versions/remove'


def arguments(tmp_path):
    sessions, payload = tmp_path / 'sessions.txt', tmp_path / 'payload.json'
    sessions.write_text('\n'.join(IDS) + '\n', encoding='utf-8')
    return ['score-versions', 'remove', 'org_1', '--sessions', str(sessions), '--payload', str(payload)], payload


def response(request):
    assert request.url.path == PATH
    return httpx.Response(200, json={'dry_run': True, 'count': 4, 'session_ids': IDS,
                                   'payload': PAYLOAD, 'payload_sha256': SHA})


def test_dry_run_saves_exact_bytes_once_and_prints_only_the_summary_and_yes_plan(tmp_path, capsys):
    argv, payload = arguments(tmp_path)
    seen = []
    assert cli(argv, response, seen) == core.CONFIRM
    output = capsys.readouterr()
    plan = json.loads(output.out)
    assert plan['changes'] == {'operation': 'remove-versions', 'method': 'POST', 'path': PATH,
                               'query': {'dry_run': False}, 'count': 4, 'session_count': 2, 'payload_sha256': SHA}
    assert plan['confirm_command'].endswith(' --yes')
    assert payload.read_bytes() == PAYLOAD.encode('utf-8')
    assert payload.stat().st_mode & 0o777 == 0o600
    assert len(seen) == 1 and seen[0].url.params['dry_run'] == 'true'
    assert json.loads(seen[0].content) == {'session_ids': IDS}
    assert PAYLOAD not in output.out + output.err and 'synthetic-' not in output.out + output.err


@pytest.mark.parametrize('kind', ['file', 'dangling_link'])
def test_existing_payload_path_refuses_before_credentials_or_http(tmp_path, monkeypatch, capsys, kind):
    argv, payload = arguments(tmp_path)
    if kind == 'file':
        payload.write_bytes(b'keep')
    else:
        payload.symlink_to(tmp_path / 'missing-target')
    monkeypatch.setattr(keys, 'credential', lambda *a, **k: pytest.fail('must check the file before credentials'))
    seen = []
    assert cli(argv, response, seen) == core.INPUT
    assert seen == []
    assert json.loads(capsys.readouterr().err)['error_code'] == 'score_version_payload_exists'
    if kind == 'dangling_link':
        assert payload.is_symlink()
    else:
        assert payload.read_bytes() == b'keep'


def test_yes_without_a_saved_payload_refuses_before_credentials_or_http(tmp_path, monkeypatch, capsys):
    argv, payload = arguments(tmp_path)
    monkeypatch.setattr(keys, 'credential', lambda *a, **k: pytest.fail('must check the file before credentials'))
    seen = []
    assert cli([*argv, '--yes'], response, seen) == core.INPUT
    assert seen == [] and not payload.exists()
    assert json.loads(capsys.readouterr().err)['error_code'] == 'score_version_payload_missing'


def test_payload_created_after_preflight_is_not_overwritten_or_sent_to_the_api(tmp_path, monkeypatch, capsys):
    argv, payload = arguments(tmp_path)
    credential = keys.credential

    def created_during_credentials(*args, **kwargs):
        payload.write_bytes(b'concurrent copy')
        return credential(*args, **kwargs)

    monkeypatch.setattr(keys, 'credential', created_during_credentials)
    seen = []
    assert cli(argv, response, seen) == core.INPUT
    assert json.loads(capsys.readouterr().err)['error_code'] == 'score_version_payload_exists'
    assert payload.read_bytes() == b'concurrent copy' and seen == []


def test_yes_hashes_the_saved_file_for_its_single_real_call_without_printing_the_payload(tmp_path, capsys):
    argv, payload = arguments(tmp_path)
    saved = PAYLOAD.encode('utf-8') + b'\r\n'
    payload.write_bytes(saved)
    seen = []
    assert cli([*argv, '--yes'], response, seen) == 0
    output = capsys.readouterr()
    assert json.loads(output.out) == {'count': 4, 'session_count': 2}
    assert len(seen) == 1 and seen[0].url.params['dry_run'] == 'false'
    assert json.loads(seen[0].content) == {'session_ids': IDS, 'payload_sha256': hashlib.sha256(saved).hexdigest()}
    assert payload.read_bytes() == saved
    assert PAYLOAD not in output.out + output.err and 'synthetic-' not in output.out + output.err


def test_written_file_hash_mismatch_retains_the_file_and_prints_no_payload(tmp_path, monkeypatch, capsys):
    argv, payload = arguments(tmp_path)
    original = Path.read_bytes

    def changed_before_verification(path):
        if path == payload:
            path.write_bytes(PAYLOAD.encode('utf-8') + b'\n')
        return original(path)

    monkeypatch.setattr(Path, 'read_bytes', changed_before_verification)
    seen = []
    assert cli(argv, response, seen) == core.GENERAL
    output = capsys.readouterr()
    assert json.loads(output.err)['error_code'] == 'score_version_payload_mismatch'
    assert original(payload) == PAYLOAD.encode('utf-8') + b'\n'
    assert len(seen) == 1 and seen[0].url.params['dry_run'] == 'true'
    assert 'synthetic-' not in output.out + output.err


@pytest.mark.parametrize('content', [b'', b'not-a-session\n', b'\xff'])
def test_invalid_session_files_refuse_without_http_or_echoing_the_input(tmp_path, capsys, content):
    argv, payload = arguments(tmp_path)
    Path(argv[4]).write_bytes(content)
    seen = []
    assert cli(argv, response, seen) == core.INPUT
    output = capsys.readouterr()
    assert json.loads(output.err)['error_code'] == 'score_version_sessions_invalid'
    assert seen == [] and not payload.exists()
    assert 'not-a-session' not in output.out + output.err


def test_unreadable_real_payload_refuses_without_http(tmp_path, capsys):
    argv, payload = arguments(tmp_path)
    payload.mkdir()
    seen = []
    assert cli([*argv, '--yes'], response, seen) == core.INPUT
    assert json.loads(capsys.readouterr().err)['error_code'] == 'score_version_payload_unreadable'
    assert seen == []


def test_unwritable_new_payload_refuses_without_http(tmp_path, capsys):
    argv, _ = arguments(tmp_path)
    argv[-1] = str(tmp_path / 'missing-parent' / 'payload.json')
    seen = []
    assert cli(argv, response, seen) == core.INPUT
    assert json.loads(capsys.readouterr().err)['error_code'] == 'score_version_payload_write_failed'
    assert seen == []


def test_invalid_payload_response_has_a_named_error_without_printing_it(tmp_path, capsys):
    argv, _ = arguments(tmp_path)
    assert cli(argv, lambda request: httpx.Response(200, json={'count': 4, 'payload': None})) == core.GENERAL
    assert json.loads(capsys.readouterr().err)['error_code'] == 'score_version_removal_response_invalid'


def test_api_error_does_not_echo_a_payload_in_its_detail(tmp_path, capsys):
    argv, _ = arguments(tmp_path)
    assert cli(argv, lambda request: httpx.Response(409, json={'detail': PAYLOAD,
        'error_code': 'score_switch_current_run_changed', 'request_id': 'request-1'})) == core.GENERAL
    output = capsys.readouterr()
    error = json.loads(output.err)
    assert error['error_code'] == 'score_switch_current_run_changed' and error['request_id'] == 'request-1'
    assert 'synthetic-' not in output.out + output.err
