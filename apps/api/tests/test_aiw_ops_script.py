import json
import shlex
import stat
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from scripts import aiw_ops
from aiw_ops_lib import core, spec
from tests.aiw_ops_fakes import install_fake_keychain

ORG = {'organization_id': 'org_1', 'slug': 'acme', 'name': 'Acme', 'assigned_scenarios': []}
SCENARIO_ID = '11111111-1111-1111-1111-111111111111'


@pytest.fixture(autouse=True)
def keychain(monkeypatch):
    return install_fake_keychain(monkeypatch)


@pytest.fixture(autouse=True)
def config_dir(tmp_path, monkeypatch):
    monkeypatch.setenv('AIW_OPS_CONFIG_DIR', str(tmp_path / 'config'))
    monkeypatch.delenv('AIW_OPS_BASE_URL', raising=False)
    monkeypatch.delenv('AIW_OPS_PROD_URL', raising=False)
    return tmp_path / 'config'


def app_factory(client):
    @contextmanager
    def factory(base_url, headers=None, timeout=None):
        client.headers.update(headers or {})
        yield client
    return factory


def cache_token(expires_at=None):
    expires_at = expires_at or datetime.now(timezone.utc) + timedelta(hours=1)
    core.save_token('local', core.base_url('local'), 'operator@cornell.edu',
                    {'access_token': 'cached-token', 'expires_at': expires_at.isoformat()})


def mock_factory(handler, seen):
    def record(request):
        seen.append(request)
        return handler(request)

    def factory(base_url, headers=None, timeout=None):
        return httpx.Client(base_url=base_url, headers=headers, transport=httpx.MockTransport(record))
    return factory


def catalog(request):
    if request.url.path == '/v1/operator/organizations':
        return httpx.Response(200, json={'items': [ORG], 'total': 1, 'offset': 0, 'limit': 100})
    if request.url.path == '/v1/operator/scenarios':
        return httpx.Response(200, json={'items': [{'id': SCENARIO_ID, 'slug': 'data-analyst'}]})
    return None


def cli(argv, handler=catalog, seen=None):
    cache_token()
    seen = [] if seen is None else seen
    return aiw_ops.main(['--env', 'local', '--format', 'json', *argv], client_factory=mock_factory(handler, seen))


def test_prod_login_requires_explicit_destination(monkeypatch, config_dir, capsys):
    monkeypatch.setenv('AIW_OPS_BASE_URL', 'https://old-override.example')

    code = aiw_ops.main(['--format', 'json', 'login'],
                        client_factory=lambda **kwargs: pytest.fail('HTTP client must not open'))

    assert code == core.INPUT
    error = capsys.readouterr().err
    assert 'AIW_OPS_PROD_URL' in error and 'prod_url' in error
    assert str(config_dir / 'settings.json') in error


def test_prod_login_loads_settings_and_prefers_an_explicit_override(monkeypatch, config_dir, capsys):
    config_dir.mkdir()
    (config_dir / 'settings.json').write_text('{"prod_url": "https://saved.example"}')
    monkeypatch.setattr(aiw_ops.getpass, 'getpass', lambda _: 'fake-password')
    seen = []
    factory = mock_factory(lambda _: httpx.Response(200, json={
        'access_token': 'fake-token', 'expires_at': '2099-01-01T00:00:00+00:00'}), seen)
    argv = ['--format', 'json', 'login', '--email', 'operator@example.org']

    assert aiw_ops.main(argv, client_factory=factory) == 0
    monkeypatch.setenv('AIW_OPS_PROD_URL', 'https://explicit.example')
    assert aiw_ops.main(argv, client_factory=factory) == 0
    assert [request.url.host for request in seen] == ['saved.example', 'explicit.example']
    capsys.readouterr()


@pytest.mark.parametrize('url', ['', 'http://api.example', 'https://', 'https://api.example:bad'])
def test_prod_rejects_invalid_url(monkeypatch, capsys, url):
    monkeypatch.setenv('AIW_OPS_PROD_URL', url)

    code = aiw_ops.main(['--format', 'json', 'whoami'],
                        client_factory=lambda **kwargs: pytest.fail('HTTP client must not open'))

    assert code == core.INPUT
    assert 'AIW_OPS_PROD_URL' in capsys.readouterr().err


@pytest.mark.parametrize('saved_origin', [None, 'https://other.example', 'https://api.example:8443', 'http://api.example'])
def test_prod_cache_without_matching_origin_requires_login(monkeypatch, config_dir, capsys, saved_origin):
    monkeypatch.setenv('AIW_OPS_PROD_URL', 'https://api.example')
    config_dir.mkdir()
    cached = {'access_token': 'fake-token', 'expires_at': '2099-01-01T00:00:00+00:00'}
    if saved_origin is not None:
        cached['origin'] = saved_origin
    (config_dir / 'prod.json').write_text(json.dumps(cached))

    code = aiw_ops.main(['--format', 'json', 'whoami', '--use-login'],
                        client_factory=lambda **kwargs: pytest.fail('HTTP client must not open'))

    assert code == core.AUTH
    assert '--env prod login' in capsys.readouterr().err


def test_login_caches_a_private_token_that_authorizes_operator_reads(client, monkeypatch, config_dir, capsys):
    monkeypatch.setattr('builtins.input', lambda _prompt: 'Operator@Cornell.edu')
    monkeypatch.setattr(aiw_ops.getpass, 'getpass', lambda _prompt: 'operator-password-test')
    factory = app_factory(client)

    assert aiw_ops.main(['--env', 'local', 'login'], client_factory=factory) == 0
    token_file = config_dir / 'local.json'
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert 'operator-password-test' not in token_file.read_text()
    capsys.readouterr()

    assert aiw_ops.main(['--env', 'local', 'whoami', '--format', 'json'], client_factory=factory) == 0
    assert json.loads(capsys.readouterr().out)['subject'] == 'operator@cornell.edu'


def test_login_reprompts_only_the_password_after_a_wrong_one(client, monkeypatch, config_dir):
    passwords = iter(['wrong', 'operator-password-test'])
    monkeypatch.setattr(aiw_ops.getpass, 'getpass', lambda _prompt: next(passwords))
    monkeypatch.setattr('builtins.input', lambda _prompt: pytest.fail('email must not be asked again'))

    argv = ['--env', 'local', 'login', '--email', 'operator@cornell.edu']
    assert aiw_ops.main(argv, client_factory=app_factory(client)) == 0
    assert (config_dir / 'local.json').exists()


def test_login_stops_after_three_wrong_passwords_with_the_auth_code(client, monkeypatch, config_dir, capsys):
    prompts = []
    monkeypatch.setattr(aiw_ops.getpass, 'getpass', lambda prompt: prompts.append(prompt) or 'wrong')

    argv = ['--env', 'local', '--format', 'json', 'login', '--email', 'operator@cornell.edu']
    assert aiw_ops.main(argv, client_factory=app_factory(client)) == core.AUTH
    assert len(prompts) == 3
    error = json.loads(capsys.readouterr().err.splitlines()[-1])
    assert error['status'] == 401 and 'allowlist' in error['remediation']
    assert not (config_dir / 'local.json').exists()


def test_expired_token_exits_with_the_auth_code_before_any_request(capsys):
    core.save_token('local', 'http://127.0.0.1:8881', 'operator@cornell.edu',
                    {'access_token': 't', 'expires_at': '2020-01-01T00:00:00+00:00'})
    seen = []

    assert aiw_ops.main(['--env', 'local', '--format', 'json', 'whoami'], client_factory=mock_factory(catalog, seen)) == core.AUTH
    assert 'login' in json.loads(capsys.readouterr().err)['remediation']
    assert seen == []


def test_a_write_without_yes_prints_its_resolved_plan_and_sends_nothing(capsys):
    seen = []

    assert cli(['assign', 'acme', 'data-analyst'], seen=seen) == core.CONFIRM
    envelope = json.loads(capsys.readouterr().out)
    assert envelope['changes'] == {
        'operation': 'assign-scenario', 'method': 'POST', 'path': '/v1/operator/organizations/org_1/scenarios',
        'body': {'scenario_id': SCENARIO_ID, 'mode': 'pinned', 'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback'}}
    assert envelope['confirm_command'].endswith('assign acme data-analyst --yes')
    assert all(request.method == 'GET' for request in seen)


@pytest.mark.parametrize('flags,body', [
    ([], {'scenario_id': SCENARIO_ID, 'mode': 'pinned', 'condition_assignment': 'fixed', 'feedback_condition': 'ai_feedback'}),
    (['--randomized'], {'scenario_id': SCENARIO_ID, 'mode': 'pinned', 'condition_assignment': 'randomized'}),
], ids=['fixed-default', 'randomized'])
def test_assign_with_yes_sends_an_idempotent_request(flags, body):
    seen = []

    def handler(request):
        return catalog(request) or httpx.Response(201, json={'id': 'assignment'})

    assert cli(['assign', 'acme', 'data-analyst', *flags, '--yes'], handler, seen) == 0
    assert (seen[-1].method, seen[-1].url.path) == ('POST', '/v1/operator/organizations/org_1/scenarios')
    assert json.loads(seen[-1].content) == body
    assert seen[-1].headers['Idempotency-Key']
    assert seen[-1].headers['Authorization'] == 'Bearer cached-token'


def test_links_issue_uploads_emails_and_saves_links_without_printing_them(tmp_path, capsys):
    seen = []
    links = b'email,link\nalice@acme.example,https://acme.example/l/token\n'

    def handler(request):
        if request.url.path.endswith('/employee-uploads'):
            return httpx.Response(201, json={'id': 'batch_1', 'links_issued': 1})
        if request.url.path.endswith('/batch_1/links.csv'):
            return httpx.Response(200, content=links, headers={'content-type': 'text/csv'})
        return catalog(request)

    out = tmp_path / 'links.csv'
    argv = ['links', 'issue', 'acme', 'data-analyst', '--email', 'alice@acme.example', '--out', str(out)]
    assert cli(argv, handler) == core.CONFIRM
    changes = json.loads(capsys.readouterr().out)['changes']
    assert changes['body'] == {'scenario_id': SCENARIO_ID, 'file': '<file emails.csv, 25 bytes>'}
    assert cli([*argv, '--yes'], handler, seen) == 0

    upload = next(r for r in seen if r.url.path == '/v1/operator/organizations/org_1/employee-uploads')
    assert upload.headers['Idempotency-Key']
    assert f'name="scenario_id"\r\n\r\n{SCENARIO_ID}'.encode() in upload.content
    assert b'email\nalice@acme.example\n' in upload.content
    assert out.read_bytes() == links
    assert 'alice@acme.example' not in capsys.readouterr().out


def test_runs_export_polls_the_job_then_saves_the_zip(tmp_path, monkeypatch):
    monkeypatch.setattr(aiw_ops.time, 'sleep', lambda _seconds: None)
    seen = []
    base = '/v1/operator/organizations/org_1/assessment-runs/run_1/research-export'
    statuses = iter(['running', 'completed'])

    def handler(request):
        if request.url.path == f'{base}/raw':
            return httpx.Response(202, json={'job_id': 'job_1', 'kind': 'raw', 'status': 'pending'})
        if request.url.path == f'{base}/jobs/job_1':
            return httpx.Response(200, json={'job_id': 'job_1', 'kind': 'raw', 'status': next(statuses), 'error_code': None, 'filename': 'raw.zip'})
        if request.url.path == f'{base}/jobs/job_1/download':
            return httpx.Response(200, content=b'zip-bytes')
        return catalog(request)

    out = tmp_path / 'raw.zip'
    assert cli(['runs', 'export', 'acme', 'run_1', '--kind', 'raw', '--out', str(out), '--yes'], handler, seen) == 0
    assert [r.method for r in seen if r.url.path == f'{base}/raw'] == ['POST']
    assert [r.url.path for r in seen].count(f'{base}/jobs/job_1') == 2
    assert out.read_bytes() == b'zip-bytes'


def test_call_builds_any_operation_from_the_contract():
    seen = []

    def handler(request):
        return catalog(request) or httpx.Response(201, json={'membership_id': 'm1'})

    argv = ['call', 'operator-staff-add', 'acme', '-f', 'email=admin@acme.example', '-f', 'role=org_admin', '--yes']
    assert cli(argv, handler, seen) == 0
    assert (seen[-1].method, seen[-1].url.path) == ('POST', '/v1/operator/organizations/org_1/staff')
    assert json.loads(seen[-1].content) == {'email': 'admin@acme.example', 'role': 'org_admin'}


def test_call_sends_declared_query_fields_and_shapes_the_output(capsys):
    seen = []

    def handler(request):
        return httpx.Response(200, json={'days': 7, 'daily': [{'day': 'd1', 'usd': 1}], 'by_model': []})

    assert cli(['call', 'get-operator-spend', '-F', 'days=7', '--query', 'daily[0]', '--fields', 'usd'], handler, seen) == 0
    assert seen[-1].url.params['days'] == '7'
    assert json.loads(capsys.readouterr().out) == {'usd': 1}


@pytest.mark.parametrize('argv,code', [
    (['call', 'employee-upload-links', 'acme', 'batch_1'], core.INPUT),
    (['call', 'get-operator-organization'], core.INPUT),
    (['call', 'get-operator-spend', '-f', 'unknown=1'], core.INPUT),
    (['call', 'no-such-operation'], core.NOT_FOUND),
    (['assignments', 'missing-org'], core.NOT_FOUND),
], ids=['file-needs-out', 'missing-path-arg', 'unknown-field', 'unknown-operation', 'unknown-slug'])
def test_input_problems_exit_with_typed_codes_and_remediation(argv, code, capsys):
    assert cli(argv) == code
    assert json.loads(capsys.readouterr().err)['remediation']


@pytest.mark.parametrize('status,code', [(404, core.NOT_FOUND), (422, core.INPUT), (409, core.GENERAL), (403, core.AUTH)])
def test_api_errors_map_to_exit_codes(status, code, capsys):
    def handler(request):
        return httpx.Response(status, json={'detail': 'Scenario already assigned', 'error_code': 'conflict', 'request_id': 'r1'})

    assert cli(['call', 'scenario-library'], handler) == code
    error = json.loads(capsys.readouterr().err)
    assert (error['status'], error['error_code'], error['request_id']) == (status, 'conflict', 'r1')
    assert error['detail'].endswith('"Scenario already assigned"')


def test_every_operator_operation_in_the_contract_is_described():
    operations = spec.operations()
    assert {'assign-scenario', 'employee-upload', 'create-org', 'publish-family'} <= set(operations)
    for op in operations.values():
        described = spec.describe(op)
        assert described['path_params'] == list(op.path_params)
        assert op.mutation == (op.method != 'GET')


def test_table_output_lists_scalar_columns():
    table = core.render([{'slug': 'acme', 'name': 'Acme', 'assigned_scenarios': []}], as_json=False)
    assert table.splitlines() == ['slug  name', 'acme  Acme']


def test_login_without_an_interactive_terminal_explains_where_to_run_it(monkeypatch, capsys):
    def closed(_prompt):
        raise EOFError

    monkeypatch.setattr('builtins.input', closed)
    assert aiw_ops.main(['--env', 'local', '--format', 'json', 'login'], client_factory=mock_factory(catalog, [])) == core.AUTH
    assert 'separate terminal' in json.loads(capsys.readouterr().err)['remediation']


@pytest.mark.parametrize("yes", [False, True])
def test_links_reset_checks_before_confirmation_and_keeps_email_private(yes, capsys):
    seen = []
    result = {"dry_run": not yes, "expires_at": "2027-01-11T00:00:00Z"}

    def handler(request):
        return catalog(request) or httpx.Response(200, json=result)

    args = ["links", "reset", "acme", "--email", "private@acme.example"]
    if yes:
        args += ["--yes", "--reason", "could_not_start"]
    assert cli(args, handler, seen) == (0 if yes else core.CONFIRM)
    lookup, reset = seen
    assert lookup.method == "GET"
    assert (reset.method, reset.url.path) == ("POST", "/v1/operator/organizations/org_1/employee-reset")
    assert json.loads(reset.content) == {
        "email": "private@acme.example", "dry_run": not yes, **({"reason": "could_not_start"} if yes else {}),
    }
    output = capsys.readouterr()
    assert "private@acme.example" not in output.out + output.err
    payload = json.loads(output.out)
    assert (payload if yes else payload["changes"]) == result


@pytest.mark.parametrize("emails", [
    ["--email", "first@acme.example", "--email", "last@acme.example"],
    ["--email=last@acme.example"],
    ["--email=first@acme.example", "--em", "last@acme.example"],
])
def test_links_reset_confirmation_uses_only_parsed_options(capsys, emails):
    result = {"dry_run": True, "expires_at": "2027-01-11T00:00:00Z"}
    seen = []
    args = ["links", "reset", "org_1", *emails, "--reason=other"]
    assert cli(args, lambda _: httpx.Response(200, json=result), seen) == core.CONFIRM
    assert json.loads(seen[0].content) == {"email": "last@acme.example", "reason": "other", "dry_run": True}
    output = capsys.readouterr()
    assert "@acme.example" not in output.out + output.err
    plan = json.loads(output.out)
    assert plan["changes"] == result
    assert shlex.split(plan["confirm_command"])[-8:] == [
        "links", "reset", "org_1", "--email", "<email>", "--reason", "other", "--yes",
    ]


def test_links_reset_refused_plan_returns_api_code(capsys):
    def handler(request):
        return httpx.Response(409, json={"error_code": "employee_task_started", "detail": "employee_task_started"})

    assert cli(["links", "reset", "org_1", "--email", "private@acme.example"], handler) == core.GENERAL
    output = capsys.readouterr()
    assert not output.out and "private@acme.example" not in output.err
    assert json.loads(output.err)["error_code"] == "employee_task_started"


def test_generic_reset_plan_omits_employee_email(capsys):
    assert cli(["call", "employee-reset", "org_1", "-f", "email=private@acme.example", "-F", "dry_run=false"]) == core.CONFIRM
    output = capsys.readouterr()
    assert "private@acme.example" not in output.out + output.err
