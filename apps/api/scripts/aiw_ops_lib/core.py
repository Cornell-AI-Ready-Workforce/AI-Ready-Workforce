"""Shared pieces of the aiw_ops CLI: exit codes, errors, token cache, HTTP calls and output."""

import json
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
import jmespath

LOCAL_URL = 'http://127.0.0.1:8881'
DEFAULT_PORTS = {'http': 80, 'https': 443}
PROGRAM = 'uv run python apps/api/scripts/aiw_ops.py'

# Exit codes. Callers branch on these, not on message text.
GENERAL, AUTH, INPUT, CONFIRM, NOT_FOUND = 1, 2, 3, 4, 5
KINDS = {GENERAL: 'error', AUTH: 'auth', INPUT: 'input', CONFIRM: 'confirmation_required', NOT_FOUND: 'not_found'}


class OpsError(Exception):
    def __init__(self, message, code=GENERAL, remediation=None, status=None, api=None):
        super().__init__(message)
        self.code, self.remediation, self.status = code, remediation, status
        self.api = api or {}  # error_code and request_id from the API, for log lookups


class Confirm(Exception):
    def __init__(self, plan):
        self.plan = plan


def report_error(error: OpsError, as_json: bool) -> int:
    if as_json:
        payload = {'error': KINDS[error.code], 'status': error.status, **error.api, 'detail': str(error), 'remediation': error.remediation}
        print(json.dumps({k: v for k, v in payload.items() if v is not None}), file=sys.stderr)
    else:
        print(f'error: {error}', file=sys.stderr)
        if error.api:
            print('       ' + ' '.join(f'{k}={v}' for k, v in error.api.items()), file=sys.stderr)
        if error.remediation:
            print(f'hint: {error.remediation}', file=sys.stderr)
    return error.code


def origin(url: str) -> str:
    """Normalize the scheme, host and effective port for credential storage."""
    parsed = httpx.URL(url)
    if parsed.scheme not in DEFAULT_PORTS or not parsed.host:
        raise OpsError('The API URL must have an HTTP or HTTPS origin.', INPUT)
    host = f'[{parsed.host}]' if ':' in parsed.host else parsed.host
    port = None if parsed.port == DEFAULT_PORTS[parsed.scheme] else parsed.port
    return f'{parsed.scheme}://{host}' + (f':{port}' if port is not None else '')


def base_url(env: str) -> str:
    if env == 'local':
        return os.getenv('AIW_OPS_BASE_URL', LOCAL_URL)
    settings_path = token_path(env).with_name('settings.json')
    hint = f'Set AIW_OPS_PROD_URL or prod_url in {settings_path}.'
    url = os.getenv('AIW_OPS_PROD_URL')
    if url is None:
        try:
            settings = json.loads(settings_path.read_text())
        except FileNotFoundError:
            settings = {}
        except (OSError, ValueError):
            raise OpsError(f'Cannot read {settings_path} as JSON.', INPUT, hint) from None
        url = settings.get('prod_url') if isinstance(settings, dict) else None
    try:
        if isinstance(url, str) and origin(url).startswith('https://'):
            return url
    except (httpx.InvalidURL, OpsError):
        pass
    raise OpsError('The prod destination requires an HTTPS URL.', INPUT, hint)


def token_path(env: str) -> Path:
    return Path(os.getenv('AIW_OPS_CONFIG_DIR') or Path.home() / '.config' / 'aiw-ops') / f'{env}.json'


def load_token(env: str, url: str) -> str:
    login = f'Run: {PROGRAM} --env {env} login'
    try:
        cached = json.loads(token_path(env).read_text())
    except FileNotFoundError:
        raise OpsError(f'Not logged in to {env}.', AUTH, login) from None
    if cached.get('origin') != origin(url):
        raise OpsError(f'The saved {env} login is not for this API origin.', AUTH, login)
    if datetime.fromisoformat(cached['expires_at']) <= datetime.now(timezone.utc):
        raise OpsError(f'The {env} operator token expired.', AUTH, login)
    return cached['access_token']


def save_token(env: str, url: str, email: str, payload: dict) -> Path:
    cached = {'origin': origin(url), 'email': email, 'access_token': payload['access_token'],
              'expires_at': payload['expires_at']}
    path = token_path(env)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as handle:
        json.dump(cached, handle)
    return path


def http_error(response: httpx.Response) -> OpsError:
    try:
        body = response.json()
    except ValueError:
        body = {}
    body = body if isinstance(body, dict) else {}
    detail = body.get('detail', response.text)
    api = {k: body[k] for k in ('error_code', 'request_id') if body.get(k)}
    status = response.status_code
    message = f'{response.request.method} {response.request.url.path} failed: {json.dumps(detail)}'
    if status in (401, 403):
        return OpsError(message, AUTH, f'Log in again: {PROGRAM} login', status, api)
    if status in (404, 405):
        return OpsError(message, NOT_FOUND, 'Check the ids, or that this API version serves the operation.', status, api)
    if status in (400, 413, 422):
        return OpsError(message, INPUT, f'Check the request against: {PROGRAM} schema OPERATION', status, api)
    return OpsError(message, GENERAL, None, status, api)


def check(response: httpx.Response) -> httpx.Response:
    if not response.is_success:
        raise http_error(response)
    return response


class Ops:
    """An authenticated operator client that resolves slugs to ids."""

    def __init__(self, client: httpx.Client):
        self.client = client
        self._orgs = None
        self._scenarios = None

    def request(self, method, path, *, params=None, body=None, data=None, files=None, idempotent=False):
        headers = {'Idempotency-Key': str(uuid.uuid4())} if idempotent else {}
        response = check(self.client.request(method, path, params=params, json=body, data=data, files=files, headers=headers))
        if not response.content:
            return None
        return response.json() if 'json' in response.headers.get('content-type', '') else response.text

    def get(self, path, **params):
        return self.request('GET', path, params={k: v for k, v in params.items() if v is not None})

    def download(self, path, out: Path) -> dict:
        with self.client.stream('GET', path) as response:
            if not response.is_success:
                response.read()
                raise http_error(response)
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open('wb') as handle:
                for chunk in response.iter_bytes():
                    handle.write(chunk)
        return {'saved': str(out), 'bytes': out.stat().st_size}

    def organizations(self, include_archived=True) -> list[dict]:
        items, offset = [], 0
        while True:
            page = self.get('/v1/operator/organizations', offset=offset, limit=100, include_archived=str(include_archived).lower())
            items += page['items']
            offset += len(page['items'])
            if not page['items'] or offset >= page['total']:
                return items

    def org_id(self, ref: str) -> str:
        if ref.startswith('org_'):
            return ref
        self._orgs = self._orgs if self._orgs is not None else self.organizations()
        match = [row['organization_id'] for row in self._orgs if ref in (row['organization_id'], row['slug'])]
        if not match:
            raise OpsError(f'No organization has id or slug {ref!r}.', NOT_FOUND, f'List organizations: {PROGRAM} orgs')
        return match[0]

    def scenario_id(self, ref: str) -> str:
        try:
            return str(uuid.UUID(ref))
        except ValueError:
            pass
        self._scenarios = self._scenarios if self._scenarios is not None else self.get('/v1/operator/scenarios')['items']
        match = [row['id'] for row in self._scenarios if row['slug'] == ref]
        if not match:
            raise OpsError(f'No scenario has id or registered slug {ref!r}.', NOT_FOUND, f'List scenarios: {PROGRAM} scenarios')
        return match[0]

    def resolve(self, name: str, value):
        """Accept a slug wherever the API takes an organization or scenario id."""
        if name == 'organization_id':
            return self.org_id(value)
        if name == 'scenario_id' and isinstance(value, str):
            return self.scenario_id(value)
        return value


def shape(result, fields: list[str] | None, query: str | None):
    if query:
        result = jmespath.search(query, result)
    if not fields:
        return result

    def pick(row):
        return {k: row.get(k) for k in fields} if isinstance(row, dict) else row
    if isinstance(result, list):
        return [pick(row) for row in result]
    if isinstance(result, dict) and isinstance(result.get('items'), list):
        return [pick(row) for row in result['items']]
    return pick(result)


def cell(value, width=64) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text if len(text) <= width else text[:width - 1] + '…'


def render(result, as_json: bool) -> str:
    if as_json or isinstance(result, str):
        return result if isinstance(result, str) else json.dumps(result, indent=2, default=str)
    rows = result['items'] if isinstance(result, dict) and isinstance(result.get('items'), list) else result
    if isinstance(rows, list) and rows and all(isinstance(row, dict) for row in rows):
        columns = [k for k in rows[0] if not isinstance(rows[0][k], (dict, list))] or list(rows[0])
        table = [columns] + [[cell(row.get(c)) for c in columns] for row in rows]
        widths = [max(len(line[i]) for line in table) for i in range(len(columns))]
        return '\n'.join('  '.join(v.ljust(w) for v, w in zip(line, widths)).rstrip() for line in table)
    if isinstance(rows, dict):
        width = max((len(k) for k in rows), default=0)
        return '\n'.join(f'{k.ljust(width)}  {cell(v, 100)}' for k, v in rows.items())
    return json.dumps(rows, indent=2, default=str)
