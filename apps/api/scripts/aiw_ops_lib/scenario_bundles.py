"""Scenario bundle commands: keep a library scenario in a local folder, and pull, push, import or revert it.

Folder: manifest.yaml; publish.yaml (absent for a draft); materials/ATTEMPT/FILE with FILE.metadata.yaml beside
each file, where FILE is the material's `file` and the metadata keeps its title as `path`; .aiw-scenario.json, the
pull state (scenario_id, version, digest and API origin). The manifest keys materials_dir and publish_template name
the materials folder and the publish file. scoring/ holds the scoring unit (aiw_ops_lib/scoring_folder.py).
"""

import hashlib
import json
import os
import shutil
import tempfile
import uuid
from pathlib import Path, PurePosixPath

import yaml

import curation_sync  # load_material_groups is the folder reader that the server import accepts
from aiw_ops_lib import keychain, scoring_folder
from aiw_ops_lib.core import GENERAL, INPUT, PROGRAM, Confirm, Ops, OpsError, check

BASE = '/v1/operator/scenario-library/scenarios'
MANIFEST, STATE = 'manifest.yaml', '.aiw-scenario.json'
METADATA = curation_sync.METADATA_SUFFIX
STATE_KEYS = ('scenario_id', 'version', 'digest', 'origin')


def canonical(value) -> bytes:
    # Duplicates canonical_bytes in app/services/scenario_bundle_rules.py, which imports the database layer.
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False).encode()


def digest(bundle: dict) -> str:
    return hashlib.sha256(canonical(bundle)).hexdigest()


def _name(value, label: str, *, single: bool) -> str:
    path = PurePosixPath(value) if isinstance(value, str) else None
    if (path is None or path.is_absolute() or str(path) != value or value in ('', '.') or '..' in path.parts
            or (single and len(path.parts) != 1) or value.endswith(METADATA)):
        raise OpsError(f'{label} {value!r} is not a safe relative path.', INPUT)
    return value


def _layout(manifest: dict) -> tuple[str, str]:
    materials = _name(manifest.get('materials_dir'), 'manifest materials_dir', single=True)
    publish = _name(manifest.get('publish_template'), 'manifest publish_template', single=True)
    if len({materials, publish, MANIFEST, STATE}) != 4:
        raise OpsError('manifest materials_dir and publish_template must be distinct names.', INPUT)
    return materials, publish


def _yaml_error(message: str, exc: yaml.YAMLError) -> OpsError:
    # Parser text can quote authored values, such as an undefined alias; report the position and a repeated key only.
    mark = getattr(exc, 'problem_mark', None)
    at = f' at line {mark.line + 1}, column {mark.column + 1}' if mark else ''
    repeated = f': duplicate key {exc.key!r}' if isinstance(exc, curation_sync.DuplicateKeyError) else ''
    return OpsError(f'{message}{at}{repeated}.', INPUT)


def _yaml(path: Path, *, required: bool):
    try:
        value = curation_sync.load_yaml(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        if required:
            raise OpsError(f'{path} is missing.', INPUT) from None
        return None
    except UnicodeDecodeError:
        raise OpsError(f'{path} is not UTF-8 text.', INPUT) from None
    except yaml.YAMLError as exc:
        raise _yaml_error(f'{path} is not valid YAML', exc) from None
    if not isinstance(value, dict):
        raise OpsError(f'{path} must hold a YAML mapping.', INPUT)
    return value


def read_folder(root: Path, *, verbatim: bool = False) -> dict:
    """Read for authoring, or verbatim to compare against a stored digest."""
    manifest = _yaml(root / MANIFEST, required=True)
    materials_dir, publish_name = _layout(manifest)
    publish = _yaml(root / publish_name, required=False)
    try:
        materials = curation_sync.load_material_groups(root / materials_dir, include_file=True, verbatim=verbatim)
    except ValueError as exc:
        if isinstance(exc.__cause__, yaml.YAMLError):
            # curation_sync appends the parser text to the file name.
            raise _yaml_error(str(exc).removesuffix(f': {exc.__cause__}'), exc.__cause__) from None
        api = {'error_code': str(exc)} if str(exc) in {'document_presentation_unsupported', 'document_block_unsupported'} else None
        raise OpsError(str(exc).splitlines()[0], INPUT, api=api) from None
    bundle = {'manifest': manifest, 'publish': publish, 'materials': materials}
    scoring = scoring_folder.read(root, _yaml, (materials_dir, publish_name))
    if scoring is not None:
        bundle['scoring'] = scoring
    try:
        return json.loads(json.dumps(bundle, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise OpsError(f'{root} holds a value that JSON cannot carry: {exc}.', INPUT, 'Quote dates and other special values in the YAML.') from None


class _Dumper(yaml.SafeDumper):
    pass


# Multi-line text as literal blocks; a YAML reader turns a raw NEL (U+0085) into a line feed, so escape it.
_Dumper.add_representer(str, lambda dumper, value: dumper.represent_scalar(
    'tag:yaml.org,2002:str', value, style='"' if '\x85' in value else '|' if '\n' in value else None))


def _dump(value) -> str:
    return yaml.dump(value, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=1_000_000)


def _render(bundle: dict) -> dict[PurePosixPath, str]:
    """Every file of the folder, by relative path."""
    materials_dir, publish_name = _layout(bundle['manifest'])
    files = {PurePosixPath(MANIFEST): _dump(bundle['manifest'])}
    if bundle['publish'] is not None:
        files[PurePosixPath(publish_name)] = _dump(bundle['publish'])
    for attempt, items in bundle['materials'].items():
        for item in items:
            path = PurePosixPath(materials_dir, _name(attempt, 'attempt key', single=True),
                                 _name(item['file'], f'material {attempt}/{item["id"]} file', single=False))
            files[path] = item['content']
            files[path.with_name(path.name + METADATA)] = _dump({'id': item['id'], **item['metadata']})
    if bundle.get('scoring') is not None:
        files.update(scoring_folder.render(bundle['scoring'], _dump, (materials_dir, publish_name)))
    # The server refuses paths that one folder cannot hold side by side (case, Unicode form, file and folder, length).
    return files


def _mkdirs(root: Path, relative: PurePosixPath) -> None:
    for part in relative.parts:
        root = root / part
        root.mkdir(mode=0o700, exist_ok=True)


def _put(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'wb') as handle:
        handle.write(text.encode('utf-8'))


def _state(root: Path) -> dict:
    try:
        state = json.loads((root / STATE).read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise OpsError(f'{root} has no {STATE}.', INPUT, f'Pull the scenario first: {PROGRAM} scenarios pull SCENARIO --dir DIR') from None
    except ValueError:
        state = None
    if not isinstance(state, dict) or not all(key in state for key in STATE_KEYS) or not _canonical_uuid(state['scenario_id']):
        raise OpsError(f'{root / STATE} is not a pull state.', INPUT, 'Pull the scenario into a new folder.')
    return state


def _canonical_uuid(value) -> bool:
    # The id goes into request paths, so it must be exactly a UUID.
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _save_state(root: Path, state: dict) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f'{STATE}.', dir=root)
    with os.fdopen(fd, 'wb') as handle:
        handle.write((json.dumps({key: state[key] for key in STATE_KEYS}, indent=2) + '\n').encode('utf-8'))
    os.replace(temporary, root / STATE)


def _same_origin(root: Path, state: dict, origin: str) -> None:
    if state['origin'] != origin:
        raise OpsError(f'{root} belongs to {state["origin"]}, not to {origin}.', INPUT,
                       f'Use the --env of {state["origin"]}, or pull from {origin} into a new folder.')


def _hidden(relative: PurePosixPath) -> bool:
    # Finder and editors add hidden files such as .DS_Store; the material reader skips them too.
    return any(part.startswith('.') for part in relative.parts)


def _local_changes(root: Path, state: dict) -> str | None:
    try:
        bundle = read_folder(root, verbatim=True)
    except OpsError as exc:
        return f'it does not load: {exc}'
    if digest(bundle) != state['digest']:
        return f'it differs from version {state["version"]}'
    present = {PurePosixPath(path.relative_to(root).as_posix()) for path in root.rglob('*') if not path.is_dir()}
    extra = sorted(str(path) for path in present - set(_render(bundle)) if not _hidden(path))
    return 'it holds files outside the bundle: ' + ', '.join(extra[:5]) if extra else None


def _check_target(root: Path, scenario_id: str, origin: str) -> None:
    """A pull writes only into a new folder, a folder with hidden files only, or an unedited pull of the same scenario."""
    if root.is_symlink():
        raise OpsError(f'{root} is a symbolic link.', INPUT, 'Pull into a new folder that is not a symbolic link.')
    if not root.exists() or (root.is_dir() and all(_hidden(PurePosixPath(entry.name)) for entry in root.iterdir())):
        return
    if not (root / STATE).is_file():
        raise OpsError(f'{root} is not empty and holds no {STATE}.', INPUT, 'Pull into a new or empty folder.')
    state = _state(root)
    if state['scenario_id'] != scenario_id:
        raise OpsError(f'{root} holds scenario {state["scenario_id"]}, not {scenario_id}.', INPUT, 'Pull into a new or empty folder.')
    _same_origin(root, state, origin)
    problem = _local_changes(root, state)
    if problem:
        raise OpsError(f'{root} has local changes: {problem}.', INPUT, 'Push the changes first, or pull into a new folder.')


def _differences(local: dict, stored: dict) -> list[str]:
    parts = [name for name in ('manifest', 'publish', 'scoring') if canonical(local.get(name)) != canonical(stored.get(name))]
    attempts = sorted(local['materials'].keys() | stored['materials'].keys())
    parts += [f'materials/{key}' for key in attempts
              if canonical(local['materials'].get(key)) != canonical(stored['materials'].get(key))]
    return parts or ['no section; the digest forms differ']


def _write(root: Path, export: dict, origin: str) -> None:
    """Write the export beside root, prove that it reads back to the stored digest, then swap it in."""
    # Missing parents get 0700 as the folder does; existing folders keep their mode.
    _mkdirs(Path(root.anchor), PurePosixPath(root.parent.relative_to(root.anchor)))
    staging = Path(tempfile.mkdtemp(prefix=f'.{root.name}.', dir=root.parent))
    try:
        for relative, text in _render(export['bundle']).items():
            _mkdirs(staging, relative.parent)
            _put(staging / relative, text)
        local = read_folder(staging, verbatim=True)
        if digest(local) != export['digest']:
            raise OpsError('The folder does not reproduce the stored bundle; it differs in '
                           + ', '.join(_differences(local, export['bundle'])) + '.', GENERAL,
                           'Nothing was written. Report the scenario id and version to the platform team.')
        _save_state(staging, {**export, 'origin': origin})
        # The folder can change while the export downloads, so check it again just before the swap.
        _check_target(root, export['scenario_id'], origin)
        if root.exists():
            _replace(staging, root)
        else:
            os.rename(staging, root)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _replace(staging: Path, root: Path) -> None:
    old = staging.with_name(staging.name + '.old')
    try:
        os.rename(root, old)
    except OSError as exc:
        raise OpsError(f'Pull could not move {root} aside ({exc.strerror}); the folder is unchanged.', GENERAL) from None
    try:
        os.rename(staging, root)
    except OSError as exc:
        try:
            os.rename(old, root)
        except OSError:
            raise OpsError(f'Pull could not install {root} ({exc.strerror}); the original folder is now {old}.',
                           GENERAL, f'Move {old} back to {root}.') from None
        raise OpsError(f'Pull could not install {root} ({exc.strerror}); the folder is unchanged.', GENERAL) from None
    shutil.rmtree(old)


def _post(ops: Ops, path: str, body: dict, remediation: str) -> dict:
    try:
        return ops.request('POST', path, body=body)
    except OpsError as exc:
        if exc.status == 409 and exc.api.get('error_code') == 'stale_version':
            raise OpsError(str(exc), GENERAL, remediation, 409, exc.api) from None
        raise


def _plan(ops: Ops, operation: str, result: dict, **extra) -> dict:
    # The approver checks the target by the server's slug and name, not by the local state file.
    target = ops.get(f'/v1/operator/scenarios/{result["scenario_id"]}')
    keys = ('scenario_id', 'from_version', 'version', 'status', 'diff', 'follow_latest', 'follow_latest_skipped')
    return {'operation': operation, 'slug': target['slug'], 'name': target['name'], **extra,
            **{key: result[key] for key in keys}}


def _unchanged(result: dict, root: Path | None = None) -> dict:
    where = f'{root} matches' if root else 'the revert target equals'
    return {'scenario_id': result['scenario_id'], 'unchanged': True, 'version': result['version'],
            'detail': f'No changes: {where} version {result["version"]}.'}


def pull(ops: Ops, args, url: str) -> dict:
    scenario_id, root, origin = ops.scenario_id(args.scenario), Path(args.dir).absolute(), keychain.origin(url)
    _check_target(root, scenario_id, origin)
    export = ops.get(f'{BASE}/{scenario_id}/bundle', version=args.version)
    _write(root, export, origin)
    return {'scenario_id': scenario_id, 'version': export['version'], 'digest': export['digest'],
            'status': 'draft' if export['bundle']['publish'] is None else 'published', 'dir': str(root)}


def push(ops: Ops, args, url: str) -> dict:
    root = Path(args.dir).absolute()
    state = _state(root)
    _same_origin(root, state, keychain.origin(url))
    scenario_id = state['scenario_id']
    tracked = [row for row in ops.get(f'{BASE}/{scenario_id}/revisions')['items'] if row['version'] == state['version']]
    if [row['digest'] for row in tracked] != [state['digest']]:
        raise OpsError(f'{root / STATE} does not match version {state["version"]} of scenario {scenario_id}.', INPUT,
                       f'Pull the scenario into a new folder: {PROGRAM} scenarios pull SCENARIO --dir NEW_DIR')
    body = {'expected_version': state['version'], 'bundle': read_folder(root), 'dry_run': not args.yes}
    review = scoring_folder.wording_review(body['bundle'].get('scoring'))
    result = _post(ops, f'{BASE}/{scenario_id}/push', body,
                   f'Pull the current version into a new folder: {PROGRAM} scenarios pull {scenario_id} --dir NEW_DIR. '
                   'Apply your change there, then push that folder.')
    result.update(review)
    if result['unchanged']:
        return {**_unchanged(result, root), **review}
    if not args.yes:
        raise Confirm(_plan(ops, 'push-scenario-bundle', result, dir=str(root), **review))
    _save_state(root, {**state, 'version': result['version'], 'digest': result['digest']})
    return result


def import_folder(ops: Ops, args, url: str) -> dict:
    root = Path(args.dir).absolute()
    if (root / STATE).exists():
        raise OpsError(f'{root} already holds {STATE}; it tracks a scenario.', INPUT,
                       f'Push its changes: {PROGRAM} scenarios push {args.dir}')
    result = import_bundle(ops, read_folder(root), slug=args.slug, available_to=args.available_to, dry_run=not args.yes)
    _save_state(root, {**result, 'origin': keychain.origin(url)})
    return result


def import_bundle(ops: Ops, bundle: dict, *, slug: str, available_to: str, dry_run: bool) -> dict:
    bundle_digest = digest(bundle)
    organization_id = None if available_to == 'all' else ops.org_id(available_to)
    registration = {'slug': slug, 'availability': 'restricted' if organization_id else 'all',
                    'organization_id': organization_id}
    # A retry of the same folder and slug sends the same key, so the API replays the first import.
    key = 'scenario-import-' + hashlib.sha256(f'{slug}\n{bundle_digest}'.encode()).hexdigest()
    response = check(ops.client.post(f'{BASE}/import', json={**registration, 'bundle': bundle, 'dry_run': dry_run},
                                     headers={'Idempotency-Key': key}))
    result = response.json()
    if dry_run:
        # The server ran every import check; replays names the scenario when this key already imported it.
        raise Confirm({'operation': 'import-scenario-bundle', 'method': 'POST', 'path': f'{BASE}/import', **registration,
                       'status': result['status'], 'digest': result['digest'], 'replays': result['scenario_id'],
                       'idempotency_key': key, 'materials': {k: len(v) for k, v in bundle['materials'].items()}})
    return {**result, 'replayed': response.status_code == 200}


def revisions(ops: Ops, args, url: str) -> list[dict]:
    items = ops.get(f'{BASE}/{ops.scenario_id(args.scenario)}/revisions')['items']
    return [{'version': row['version'], 'digest': row['digest'][:12], 'actor': row['actor_subject'],
             'time': row['created_at'], 'reverted_from': row['reverted_from_version']} for row in items]


def revert(ops: Ops, args, url: str) -> dict:
    scenario_id = ops.scenario_id(args.scenario)
    current = ops.get(f'{BASE}/{scenario_id}/revisions')['items'][-1]['version']
    body = {'version': args.version, 'expected_version': current, 'dry_run': not args.yes}
    result = _post(ops, f'{BASE}/{scenario_id}/revert', body, 'Run the revert again to plan it against the new version.')
    if result['unchanged']:
        return _unchanged(result)
    if not args.yes:
        raise Confirm(_plan(ops, 'revert-scenario-bundle', result, reverted_from=args.version))
    return {**result, 'next': f'Pull version {result["version"]}: {PROGRAM} scenarios pull {scenario_id} --dir DIR'}


ACTIONS = {'pull': pull, 'push': push, 'import': import_folder, 'revisions': revisions, 'revert': revert}


def run(ops: Ops, args, url: str):
    return ACTIONS[args.action](ops, args, url)


def add_commands(scenarios, command) -> None:
    """Optional actions under `scenarios`; without one, `scenarios [--org ORG]` lists scenarios as before."""
    sub = scenarios.add_subparsers(dest='action', parser_class=type(scenarios), metavar='{' + ','.join([*ACTIONS, 'check']) + '}')
    command(sub, 'check', 'dir', help_text='Run the import checks on a folder offline, with no database or API')
    pull_cmd = command(sub, 'pull', 'scenario', help_text='Save a library scenario bundle as a folder')
    pull_cmd.add_argument('--dir', required=True, help='A new or empty folder, or an unedited pull of this scenario')
    pull_cmd.add_argument('--version', type=int, help='Default: the current version')
    command(sub, 'push', 'dir', help_text='Plan a folder as the next revision; --yes applies it')
    imported = command(sub, 'import', 'dir', help_text='Import a folder as a new library scenario')
    imported.add_argument('--slug', required=True)
    imported.add_argument('--available-to', required=True, help='all, or the one ORG that may be assigned it')
    command(sub, 'revisions', 'scenario', help_text='List the revisions of a scenario')
    command(sub, 'revert', 'scenario', help_text='Plan a stored revision as the next revision; --yes applies it').add_argument(
        'version', type=int)
