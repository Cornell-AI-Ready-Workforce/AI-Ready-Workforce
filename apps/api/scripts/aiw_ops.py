"""Operate the platform as a platform operator.

Workflow commands cover the common path: orgs, scenarios, assign, links, runs.
`ops` lists every operator operation in contracts/api/openapi.yaml, `schema OP`
describes one, and `call OP` runs it. ORG takes an organization id or slug;
SCENARIO takes a scenario id or registered slug, also inside -f fields.
`scenarios pull|push|import|revisions|revert` keep a library scenario in a local folder;
`scenarios check DIR` runs the import checks on a folder offline, without credentials.
`scenarios pin DIR [--label NAME]` updates the local scoring hashes and optional version label.
`scenarios build SOURCE OUT` converts and checks a scenario in a new folder offline.

Credentials: the operator API key that the macOS Keychain holds for the API origin
(`token create`), else the cached 24-hour login. --use-login skips the key. A refused
key stops the command; the CLI never switches credentials on its own.

An API write prints its plan and exits 4 until it is re-run with --yes.
Exit codes: 0 ok, 1 error, 2 auth, 3 input, 4 confirmation required, 5 not found.
"""

import argparse
import getpass
import json
import shlex
import sys
import time
from pathlib import Path

import httpx

SCRIPT_ROOT = Path(__file__).resolve().parent
for root in (SCRIPT_ROOT.parent, SCRIPT_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from aiw_ops_lib import keys, scenario_bundles, scenario_check, score_versions, spec
from aiw_ops_lib.core import (
    AUTH, CONFIRM, GENERAL, INPUT, PROGRAM, Confirm, Ops, OpsError, base_url, check,
    render, report_error, save_token, shape, token_path,
)

FEEDBACK_CONDITIONS = ('self_reflection', 'ai_feedback', 'ai_feedback_chat')
LOGIN_SECONDS = 86_400


def execute(ops: Ops, request: spec.Request, args, out: Path | None = None):
    op = request.operation
    if op.mutation and not args.yes:
        raise Confirm(request.plan())
    if op.binary:
        if not out:
            raise OpsError(f'{op.name} returns a file.', INPUT, 'Pass --out FILE.')
        return ops.download(str(httpx.URL(request.path, params=request.query)), out)
    return ops.request(op.method, request.path, params=request.query or None, body=request.body,
                       data=request.data, files=request.files, idempotent=op.idempotent)


def run_op(ops, args, name, path_args, out=None, **fields):
    return execute(ops, spec.build(spec.operation(name), ops, path_args, extra=fields), args, out)


def email_csv(args) -> tuple:
    if args.csv:
        return spec.typed(f'@{args.csv}', multipart=True)
    return ('emails.csv', ('email\n' + ''.join(f'{e}\n' for e in args.email)).encode(), 'text/csv')


def issue_links(ops, args):
    batch = run_op(ops, args, 'employee-upload', [args.org], scenario_id=args.scenario, file=email_csv(args))
    out = args.out or Path(f'links-{args.org}-{batch["id"]}.csv')
    links = run_op(ops, args, 'employee-upload-links', [args.org, batch['id']], out=out)
    return {'batch': batch, **links}


def export_run(ops, args, sleep=time.sleep):
    job = run_op(ops, args, 'post-operator-research-export', [args.org, args.run, args.kind])
    deadline = time.monotonic() + args.timeout
    while job['status'] not in ('completed', 'failed_permanent'):
        if time.monotonic() > deadline:
            raise OpsError(f'Research export job {job["job_id"]} is still {job["status"]} after {args.timeout} s.', GENERAL,
                           f'Check later: {PROGRAM} call get-operator-research-export-job {args.org} {args.run} {job["job_id"]}')
        print(f'Research export job {job["job_id"]}: {job["status"]}', file=sys.stderr)
        sleep(2)
        job = run_op(ops, args, 'get-operator-research-export-job', [args.org, args.run, job['job_id']])
    if job['status'] == 'failed_permanent':
        raise OpsError(f'Research export job {job["job_id"]} failed: {job.get("error_code")}.')
    out = args.out or Path(job.get('filename') or f'{args.org}-{args.run}-{args.kind}.zip')
    return {'job_id': job['job_id'], **run_op(ops, args, 'get-operator-research-export-download',
                                              [args.org, args.run, job['job_id']], out=out)}


def run(ops: Ops, args, url: str):
    c = args.command
    if c == 'whoami':
        return run_op(ops, args, 'get-operator-session', [])
    if c == 'orgs':
        return ops.organizations(include_archived=args.archived)
    if c == 'scenarios' and args.action:
        return scenario_bundles.run(ops, args, url)
    if c == 'score-versions':
        return score_versions.run(ops, args, url)
    if c == 'scenarios':
        return run_op(ops, args, 'scenario-options', [args.org]) if args.org else run_op(ops, args, 'scenario-library', [])
    if c == 'assignments':
        return run_op(ops, args, 'assigned-scenarios', [args.org])
    if c == 'assign':
        arm = {'condition_assignment': 'randomized'} if args.randomized else {'condition_assignment': 'fixed', 'feedback_condition': args.feedback}
        return run_op(ops, args, 'assign-scenario', [args.org], scenario_id=args.scenario, mode=args.mode, **arm)
    if c == 'adopt':
        request = spec.build(spec.operation('adopt-scenario'), ops, [args.org, args.scenario], extra={
            'task_family_id': args.family, 'run_id': args.run, 'dry_run': args.dry_run or not args.yes})
        result = ops.request('POST', request.path, body=request.body)
        if not args.yes and not args.dry_run:
            raise Confirm(result)
        return result
    if c == 'tryout':
        if args.action == 'show':
            return run_op(ops, args, 'show-tryout', [])
        if args.action == 'list':
            return ops.get('/v1/operator/tryout/entries')
        dry_run = args.dry_run or not args.yes
        if args.action == 'remove':
            result = ops.request('DELETE', f'/v1/operator/tryout/entries/{args.key}', params={'dry_run': dry_run})
        else:
            result = ops.request('POST', '/v1/operator/tryout', body={
                'scenario_id': ops.scenario_id(args.scenario), 'key': args.key,
                'feedback_condition': args.feedback, 'dry_run': dry_run,
            })
        if not args.yes and not args.dry_run:
            raise Confirm(result)
        return result
    if c == 'unassign':
        return run_op(ops, args, 'remove-scenario', [args.org, args.scenario])
    if c == 'links':
        if args.action == 'reset':
            fields = {'email': args.email, 'dry_run': not args.yes}
            if args.reason:
                fields['reason'] = args.reason
            request = spec.build(spec.operation('employee-reset'), ops, [args.org], extra=fields)
            result = ops.request('POST', request.path, body=request.body)
            if not args.yes:
                raise Confirm(result)
            return result
        if args.action == 'issue':
            return issue_links(ops, args)
        if args.action == 'batches':
            return run_op(ops, args, 'employee-uploads', [args.org])
        return run_op(ops, args, 'employee-upload-links', [args.org, args.batch], out=args.out or Path(f'links-{args.org}-{args.batch}.csv'))
    if c == 'runs':
        return export_run(ops, args)
    if c == 'call':
        request = spec.build(spec.operation(args.operation), ops, args.args, args.field, args.typed_field, args.json)
        return execute(ops, request, args, args.out)
    raise OpsError(f'Unknown command {c!r}.', INPUT)


def offline(args):
    if args.command == 'scenarios':
        if args.action == 'build':
            from aiw_ops_lib.scenario_build import build

            return build(Path(args.source), Path(args.out))
        if args.action == 'pin':
            from aiw_ops_lib.scenario_pins import pin

            return pin(Path(args.dir), args.label)
        return scenario_check.check(args)
    if args.command == 'ops':
        return [{'operation': op.name, 'method': op.method, 'path': op.path} for op in spec.operations().values()
                if not args.filter or args.filter in op.name or args.filter in op.path]
    return spec.describe(spec.operation(args.operation))


def login(env: str, url: str, email: str | None, client: httpx.Client, attempts: int = 3) -> dict:
    try:
        email = (email or input('Operator email: ')).strip().lower()
        for attempt in range(1, attempts + 1):
            password = getpass.getpass('Operator password: ')
            response = client.post('/v1/auth/operator-token',
                                   json={'email': email, 'password': password, 'expires_in_seconds': LOGIN_SECONDS})
            if response.status_code != 401:
                break
            if attempt < attempts:
                print(f'Invalid email or password. Try the password again ({attempt + 1} of {attempts}).', file=sys.stderr)
    except EOFError:
        raise OpsError('Login needs an interactive terminal; standard input is closed.', AUTH,
                       f'Run it in a separate terminal from the repository root: {PROGRAM} --env {env} login') from None
    if response.status_code == 401:
        raise OpsError(f'Login failed {attempts} times for {email}.', AUTH,
                       f'Check that {email} is on the {env} operator allowlist and that you use the {env} operator password.', 401)
    payload = check(response).json()
    path = save_token(env, url, email, payload)
    return {'environment': env, 'email': email, 'expires_at': payload['expires_at'], 'token_file': str(path)}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise OpsError(message, INPUT, f'See: {PROGRAM} --help')


def build_parser() -> argparse.ArgumentParser:
    common = Parser(add_help=False)
    common.add_argument('--env', default=argparse.SUPPRESS, help='prod (default) or local')
    common.add_argument('--yes', action='store_true', default=argparse.SUPPRESS, help='Run a write instead of printing its plan')
    common.add_argument('--format', choices=('json', 'table'), default=argparse.SUPPRESS, help='Default: table on a terminal, JSON otherwise')
    common.add_argument('--fields', type=lambda s: s.split(','), default=argparse.SUPPRESS, help='Comma-separated top-level fields to keep')
    common.add_argument('--query', default=argparse.SUPPRESS, help='JMESPath expression applied to the result')
    common.add_argument('--use-login', action='store_true', default=argparse.SUPPRESS,
                        help='Send the cached login even when the Keychain holds an operator API key')
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, parents=[common])
    sub = parser.add_subparsers(dest='command', required=True, parser_class=Parser)

    def command(parent, name, *positionals, help_text=None):
        cmd = parent.add_parser(name, help=help_text, parents=[common])
        for positional in positionals:
            cmd.add_argument(positional)
        return cmd

    command(sub, 'login', help_text='Prompt for operator credentials and cache a token').add_argument('--email')
    command(sub, 'logout', help_text='Delete the cached token')
    command(sub, 'whoami', help_text='Show the operator session and the credential sent')
    token = command(sub, 'token', help_text='Operator API keys; key management uses the cached login').add_subparsers(
        dest='action', required=True, parser_class=Parser)
    command(token, 'create', help_text='Create a key and store it in the macOS Keychain').add_argument('--label', required=True)
    command(token, 'list', help_text='List every operator API key')
    command(token, 'revoke', 'key_id', help_text='Revoke a key and delete its Keychain item when this origin holds it')
    command(sub, 'ops', help_text='List operator operations').add_argument('filter', nargs='?')
    command(sub, 'schema', 'operation', help_text='Describe one operation')
    call = command(sub, 'call', 'operation', help_text='Run any operator operation')
    call.add_argument('args', nargs='*', help='Path parameters, in path order')
    call.add_argument('-f', '--field', action='append', default=[], help='key=value, sent as a string')
    call.add_argument('-F', '--typed-field', action='append', default=[], help='key=value as JSON (true, 3, null) or @file')
    call.add_argument('--json', help='Request body as JSON, @file, or - for stdin')
    call.add_argument('--out', type=Path, help='Save a file response here')

    command(sub, 'orgs', help_text='List organizations').add_argument('--archived', action='store_true')
    scenarios = command(sub, 'scenarios', help_text='List the scenario library, or keep a scenario in a folder')
    scenarios.add_argument('--org', help='Only scenarios this ORG can be assigned')
    actions = scenarios.add_subparsers(dest='action', parser_class=Parser)
    scenario_bundles.add_commands(actions, command)
    command(actions, 'build', 'source', 'out', help_text='Build and check a new scenario folder offline')
    pin = command(actions, 'pin', 'dir', help_text='Update the local scoring hashes offline')
    pin.add_argument('--label', metavar='NAME', help='Set the scoring version label')
    versions = command(sub, 'score-versions', help_text='Save and remove stored score versions that are not served')
    score_versions.add_commands(versions, command)
    command(sub, 'assignments', 'org', help_text='Scenarios assigned to an organization')
    assign = command(sub, 'assign', 'org', 'scenario', help_text='Assign a scenario to an organization')
    assign.add_argument('--mode', choices=('pinned', 'follow_latest'), default='pinned')
    arm = assign.add_mutually_exclusive_group()
    arm.add_argument('--feedback', choices=FEEDBACK_CONDITIONS, default='ai_feedback')
    arm.add_argument('--randomized', action='store_true', help='Each participant draws a feedback arm')
    command(sub, 'unassign', 'org', 'scenario', help_text='Remove a scenario from an organization')
    adopt = command(sub, 'adopt', 'org', 'scenario')
    adopt.add_argument('--family', required=True)
    adopt.add_argument('--run', required=True)
    adopt.add_argument('--dry-run', action='store_true')
    tryout = command(sub, 'tryout').add_subparsers(dest='action', required=True, parser_class=Parser)
    command(tryout, 'show')
    command(tryout, 'list')
    # Mirror TryoutKey so the standalone CLI can validate arguments without importing the API.
    tryout_keys = ('recovery-day', 'customer-faq', 'public-notice', 'customer-complaints')
    removal = command(tryout, 'remove')
    removal.add_argument('key', choices=tryout_keys)
    removal.add_argument('--dry-run', action='store_true')
    setter = command(tryout, 'set', 'scenario')
    setter.add_argument('--key', choices=tryout_keys, default='recovery-day')
    setter.add_argument('--feedback', choices=FEEDBACK_CONDITIONS, default='ai_feedback_chat')
    setter.add_argument('--dry-run', action='store_true')

    links = command(sub, 'links', help_text='Per-employee participation links').add_subparsers(dest='action', required=True, parser_class=Parser)
    issue = command(links, 'issue', 'org', 'scenario', help_text='Upload employee emails and save links.csv')
    emails = issue.add_mutually_exclusive_group(required=True)
    emails.add_argument('--csv', type=Path, help='CSV with an email column, or one email per line')
    emails.add_argument('--email', action='append', help='Repeat for each employee')
    issue.add_argument('--out', type=Path)
    command(links, 'batches', 'org', help_text='List upload batches')
    reset = command(links, 'reset', 'org', help_text='Check an unstarted first task, or reset it with --yes')
    reset.add_argument('--email', required=True, help='Employee email from the upload')
    reset.add_argument('--reason', choices=('link_expired', 'could_not_start', 'other'))
    command(links, 'download', 'org', 'batch', help_text='Save the links of one batch').add_argument('--out', type=Path)

    runs = command(sub, 'runs', help_text='Research exports').add_subparsers(dest='action', required=True, parser_class=Parser)
    export = command(runs, 'export', 'org', 'run', help_text='Submit, wait for, and save a research export')
    export.add_argument('--kind', choices=('raw', 'derived'), required=True)
    export.add_argument('--out', type=Path)
    export.add_argument('--timeout', type=int, default=600, help='Seconds to wait for the export job')
    return parser


def main(argv=None, client_factory=httpx.Client) -> int:
    argv = sys.argv[1:] if argv is None else argv
    as_json = not sys.stdout.isatty()
    try:
        args = build_parser().parse_args(argv)
        # Defaults live here: parent-parser actions are shared, so set_defaults would reset subcommand values.
        for name, value in {'env': 'prod', 'yes': False, 'format': None, 'fields': None, 'query': None, 'use_login': False}.items():
            vars(args).setdefault(name, value)
        as_json = args.format == 'json' or (args.format is None and not sys.stdout.isatty())
        if args.env not in ('prod', 'local'):
            raise OpsError(f'Unknown environment {args.env!r}.', INPUT, 'Use prod or local.')
        if args.command == 'logout':
            token_path(args.env).unlink(missing_ok=True)
            return 0
        if args.command in ('ops', 'schema') or (args.command == 'scenarios' and args.action in ('check', 'pin', 'build')):
            result = offline(args)
        else:
            url = base_url(args.env)
            if args.command == 'login':
                with client_factory(base_url=url, timeout=30) as client:
                    result = login(args.env, url, args.email, client)
            else:
                if args.command == 'score-versions':
                    score_versions.preflight(args)
                keys.preflight(args, spec.operation(args.operation) if args.command == 'call' else None)
                cred = keys.credential(args.env, url, use_login=args.use_login or args.command == 'token')
                with client_factory(base_url=url, headers={'Authorization': f'Bearer {cred.secret}'}, timeout=120) as client:
                    try:
                        result = keys.run(Ops(client), args, url) if args.command == 'token' else run(Ops(client), args, url)
                    except OpsError as exc:
                        raise keys.explain(exc, cred, args.env) from None
                if args.command == 'whoami':
                    result = {**result, **cred.describe()}
    except Confirm as pending:
        if args.command == 'links' and args.action == 'reset':
            argv = ['--env', args.env, 'links', 'reset', args.org, '--email', '<email>']
            if args.reason:
                argv.extend(['--reason', args.reason])
            if args.use_login:
                argv.append('--use-login')
        elif args.command == 'call' and args.operation == 'employee-reset':
            # Raw fields and inline JSON can both contain the employee's address.
            pending.plan.pop('body', None)
            argv = ['--env', args.env, 'call', args.operation, *args.args, '--json', '-']
            if args.use_login:
                argv.append('--use-login')
        envelope = {'status': 'confirmation_required', 'environment': args.env, 'changes': pending.plan,
                    'confirm_command': f'{PROGRAM} {shlex.join(argv)} --yes'}
        print(json.dumps(envelope, indent=2))
        return CONFIRM
    except OpsError as exc:
        return report_error(exc, as_json)
    except httpx.RequestError as exc:
        return report_error(OpsError(f'{type(exc).__name__}: the API at {url} is unreachable.', GENERAL,
                                     'Check the network and the destination for --env.'), as_json)
    if (args.command == 'scenarios' and args.action == 'build' and not as_json
            and not args.fields and not args.query):
        from aiw_ops_lib.scenario_build import printed

        print(printed(result))
        return 0
    result = shape(result, args.fields, args.query)
    if result is not None:
        print(render(result, as_json))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
