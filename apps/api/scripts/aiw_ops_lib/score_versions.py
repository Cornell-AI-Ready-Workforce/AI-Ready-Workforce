"""Save an unserved score-version removal payload before submitting its file hash."""

import hashlib
import os
from pathlib import Path
from uuid import UUID

from aiw_ops_lib import spec
from aiw_ops_lib.core import GENERAL, INPUT, Confirm, Ops, OpsError


def _error(code: str, message: str, *, exit_code: int = INPUT) -> OpsError:
    return OpsError(message, exit_code, api={'error_code': code})


def preflight(args) -> None:
    """Refuse existing or absent copy paths before credentials or an HTTP client."""
    if args.yes:
        if not args.payload.exists():
            raise _error('score_version_payload_missing', 'A saved payload file is required for --yes.')
    elif args.payload.exists() or args.payload.is_symlink():
        raise _error('score_version_payload_exists', 'The payload path already exists; use a new file.')


def _sessions(path: Path) -> list[str]:
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
        if not lines:
            raise ValueError
        return [str(UUID(line.strip())) for line in lines]
    except (OSError, UnicodeError, ValueError):
        raise _error('score_version_sessions_invalid', 'The sessions file must hold one UUID per line.') from None


def _hash_file(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        raise _error('score_version_payload_unreadable', 'The saved payload file cannot be read.') from None


def _request(ops: Ops, request: spec.Request):
    try:
        result = ops.request(request.operation.method, request.path, params=request.query, body=request.body)
    except OpsError as exc:
        # The copy belongs in the saved file, including when an API error quotes it.
        raise OpsError('Score-version removal failed.', exc.code, exc.remediation, exc.status, exc.api) from None
    if not isinstance(result, dict) or type(result.get('count')) is not int or result['count'] < 0:
        raise _error('score_version_removal_response_invalid', 'The removal response is invalid.', exit_code=GENERAL)
    return result


def run(ops: Ops, args, url: str):
    session_ids = _sessions(args.sessions)
    body = {'session_ids': session_ids, 'dry_run': not args.yes}
    if args.yes:
        body['payload_sha256'] = _hash_file(args.payload)
        request = spec.build(spec.operation('remove-versions'), ops, [args.org], extra=body)
        result = _request(ops, request)
        return {'count': result['count'], 'session_count': len(session_ids)}
    try:
        fd = os.open(args.payload, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise _error('score_version_payload_exists', 'The payload path already exists; use a new file.') from None
    except OSError:
        raise _error('score_version_payload_write_failed', 'The new payload file cannot be written.') from None
    try:
        with os.fdopen(fd, 'wb') as handle:
            request = spec.build(spec.operation('remove-versions'), ops, [args.org], extra=body)
            result = _request(ops, request)
            payload = result.get('payload')
            if not isinstance(payload, str):
                raise _error('score_version_removal_response_invalid', 'The removal response is invalid.', exit_code=GENERAL)
            try:
                handle.write(payload.encode('utf-8'))
            except UnicodeError:
                raise _error('score_version_removal_response_invalid', 'The removal response is invalid.', exit_code=GENERAL) from None
    except OSError:
        raise _error('score_version_payload_write_failed', 'The new payload file cannot be written.') from None
    digest = _hash_file(args.payload)
    if digest != result.get('payload_sha256'):
        raise _error('score_version_payload_mismatch', 'The written file hash differs from the removal response.', exit_code=GENERAL)
    raise Confirm({'operation': request.operation.name, 'method': request.operation.method, 'path': request.path,
                   'query': {'dry_run': False}, 'count': result['count'], 'session_count': len(session_ids),
                   'payload_sha256': digest})


def add_commands(versions, command) -> None:
    sub = versions.add_subparsers(dest='action', required=True, parser_class=type(versions))
    remove = command(sub, 'remove', 'org', help_text='Save a removal payload; --yes submits the saved file hash')
    remove.add_argument('--sessions', type=Path, required=True, help='One session id per line')
    remove.add_argument('--payload', type=Path, required=True, help='New payload file, or the saved file with --yes')
