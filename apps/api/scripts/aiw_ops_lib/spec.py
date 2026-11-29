"""Operator operations read from the committed OpenAPI contract, and requests built from CLI fields."""

import json
import re
import sys
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from urllib.parse import quote

import yaml

from aiw_ops_lib.core import INPUT, NOT_FOUND, PROGRAM, OpsError

CONTRACT = Path(__file__).resolve().parents[4] / 'contracts' / 'api' / 'openapi.yaml'
PREFIX = '/v1/operator'
CONTROL = re.compile(r'[\x00-\x1f\x7f]')


@dataclass(frozen=True)
class Operation:
    name: str
    method: str
    path: str
    summary: str
    path_params: tuple[str, ...]
    query_params: tuple[str, ...]
    idempotent: bool
    body_kind: str | None
    body_schema: dict | None
    response_type: str | None

    @property
    def mutation(self) -> bool:
        return self.method != 'GET'

    @property
    def binary(self) -> bool:
        return self.response_type is not None and 'json' not in self.response_type


@dataclass
class Request:
    operation: Operation
    path: str
    query: dict = field(default_factory=dict)
    body: dict | None = None
    data: dict | None = None
    files: dict | None = None

    def plan(self) -> dict:
        sent = self.body if self.body is not None else self.data
        if self.files:
            sent = {**(sent or {}), **{k: f'<file {name}, {len(content)} bytes>' for k, (name, content, _) in self.files.items()}}
        plan = {'operation': self.operation.name, 'method': self.operation.method, 'path': self.path}
        return plan | ({'query': self.query} if self.query else {}) | ({'body': sent} if sent is not None else {})


@cache
def contract() -> dict:
    return yaml.safe_load(CONTRACT.read_text())


def deref(schema: dict) -> dict:
    while '$ref' in schema:
        schema = contract()['components']['schemas'][schema['$ref'].rsplit('/', 1)[1]]
    return schema


@cache
def operations() -> dict[str, Operation]:
    found = {}
    for path, item in contract()['paths'].items():
        if not path.startswith(PREFIX):
            continue
        for method, spec in item.items():
            if method not in ('get', 'post', 'put', 'patch', 'delete'):
                continue
            params = spec.get('parameters', [])
            body = spec.get('requestBody', {}).get('content', {})
            body_kind = 'multipart' if 'multipart/form-data' in body else 'json' if body else None
            ok = next((r for code, r in spec.get('responses', {}).items() if code.startswith('2')), {})
            name = spec['operationId'].split('_v1_')[0].replace('_', '-')
            found[name] = Operation(
                name=name, method=method.upper(), path=path, summary=spec.get('summary', ''),
                path_params=tuple(re.findall(r'{(\w+)}', path)),
                query_params=tuple(p['name'] for p in params if p['in'] == 'query'),
                idempotent=any(p['in'] == 'header' and p['name'] == 'Idempotency-Key' for p in params),
                body_kind=body_kind,
                body_schema=deref(next(iter(body.values()))['schema']) if body else None,
                response_type=next(iter(ok.get('content', {})), None) if ok.get('content') else ('application/octet-stream' if 'download' in path or path.endswith('.zip') else None),
            )
    return found


def operation(name: str) -> Operation:
    try:
        return operations()[name]
    except KeyError:
        raise OpsError(f'Unknown operation {name!r}.', NOT_FOUND, f'List operations: {PROGRAM} ops') from None


def type_of(schema: dict) -> str:
    schema = deref(schema)
    if 'enum' in schema:
        return ' | '.join(json.dumps(v) for v in schema['enum'])
    if 'anyOf' in schema:
        return ' | '.join(type_of(s) for s in schema['anyOf'])
    if schema.get('type') == 'array':
        return f'array of {type_of(schema.get("items", {}))}'
    return schema.get('format') or schema.get('type') or schema.get('title') or 'object'


def describe(op: Operation) -> dict:
    query = {p['name']: type_of(p.get('schema', {})) for p in contract()['paths'][op.path][op.method.lower()].get('parameters', [])
             if p['in'] == 'query'}
    result = {'operation': op.name, 'method': op.method, 'path': op.path, 'summary': op.summary,
              'mutation': op.mutation, 'path_params': list(op.path_params), 'query': query}
    if op.body_schema:
        required = set(op.body_schema.get('required', []))
        result['body'] = {'kind': op.body_kind, 'fields': {
            name: type_of(prop) + ('' if name in required else ' (optional)')
            for name, prop in op.body_schema.get('properties', {}).items()}}
    result['response'] = op.response_type
    return result


def typed(value: str, multipart: bool):
    if value.startswith('@'):
        path = Path(value[1:])
        try:
            content = path.read_bytes() if multipart else path.read_text()
        except OSError as exc:
            raise OpsError(f'Cannot read {path}: {exc.strerror}.', INPUT) from None
        return (path.name, content, 'text/csv' if path.suffix == '.csv' else 'application/octet-stream') if multipart else content
    try:
        return json.loads(value)
    except ValueError:
        return value


def parse_fields(raw: list[str], typed_raw: list[str], multipart: bool) -> dict:
    fields = {}
    for pairs, convert in ((raw, False), (typed_raw, True)):
        for pair in pairs:
            key, sep, value = pair.partition('=')
            if not sep or not key:
                raise OpsError(f'Field {pair!r} is not key=value.', INPUT)
            fields[key] = typed(value, multipart) if convert else value
    return fields


def read_body(raw: str | None) -> dict:
    if not raw:
        return {}
    text = sys.stdin.read() if raw == '-' else Path(raw[1:]).read_text() if raw.startswith('@') else raw
    try:
        body = json.loads(text)
    except ValueError as exc:
        raise OpsError(f'--json is not valid JSON: {exc}.', INPUT) from None
    if not isinstance(body, dict):
        raise OpsError('--json must be a JSON object.', INPUT)
    return body


def build(op: Operation, ops, args: list[str], raw=(), typed_raw=(), body: str | None = None, extra: dict | None = None) -> Request:
    if len(args) != len(op.path_params):
        usage = ' '.join(p.upper() for p in op.path_params) or '(none)'
        raise OpsError(f'{op.name} takes {len(op.path_params)} path argument(s): {usage}.', INPUT, f'See: {PROGRAM} schema {op.name}')
    for value in args:
        if CONTROL.search(value):
            raise OpsError('Path arguments may not contain control characters.', INPUT)
    path = op.path
    for name, value in zip(op.path_params, args):
        path = path.replace('{' + name + '}', quote(str(ops.resolve(name, value)), safe=''))
    multipart = op.body_kind == 'multipart'
    fields = read_body(body) | parse_fields(raw, typed_raw, multipart) | (extra or {})
    fields = {k: (v if isinstance(v, tuple) else ops.resolve(k, v)) for k, v in fields.items()}
    request = Request(op, path, query={k: v for k, v in fields.items() if k in op.query_params})
    rest = {k: v for k, v in fields.items() if k not in op.query_params}
    if rest and not op.body_kind:
        raise OpsError(f'{op.name} takes no request body; unknown field(s): {", ".join(rest)}.', INPUT, f'See: {PROGRAM} schema {op.name}')
    if multipart:
        request.files = {k: v for k, v in rest.items() if isinstance(v, tuple)}
        request.data = {k: str(v) for k, v in rest.items() if not isinstance(v, tuple)}
    elif op.body_kind:
        request.body = rest
    return request
