"""Operator API key commands, and the credential every other command sends.

Credential order: the operator API key that the macOS Keychain holds for the API origin,
then the cached login. --use-login skips the key. The token commands always use the
cached login, because the API refuses keys on key management.
"""

import sys
from dataclasses import dataclass, field

import httpx

from aiw_ops_lib import keychain
from aiw_ops_lib.core import AUTH, GENERAL, INPUT, PROGRAM, Confirm, Ops, OpsError, load_token

KEYS_PATH = '/v1/operator/api-keys'


@dataclass(frozen=True)
class Credential:
    secret: str = field(repr=False)
    kind: str
    key_id: str | None = None

    def describe(self) -> dict:
        return {'credential': self.kind} | ({'api_key_id': self.key_id} if self.key_id else {})


def credential(env: str, url: str, *, use_login: bool) -> Credential:
    if not use_login:
        stored = keychain.read(keychain.origin(url))
        if stored is not None:
            return Credential(stored.key, 'api_key', stored.key_id)
    return Credential(load_token(env, url), 'login')


def preflight(args, operation=None) -> None:
    """Refuse before any credential is read."""
    if operation is not None and operation.path.startswith(KEYS_PATH):
        raise OpsError(f'{operation.name} manages operator API keys; call does not run it.', INPUT,
                       f'Use: {PROGRAM} --env {args.env} token create|list|revoke')
    if args.command == 'token' and args.action == 'create' and not keychain.available():
        raise OpsError(f'Operator API keys need the macOS Keychain; this system is {sys.platform}.', INPUT,
                       f'Use the 24-hour login: {PROGRAM} --env {args.env} login')


def explain(error: OpsError, cred: Credential, env: str) -> OpsError:
    """Name the key when the API refuses it; never retry with another credential."""
    if cred.kind != 'api_key' or error.status not in (401, 403):
        return error
    if error.status == 401:
        return OpsError(f'The API refused operator API key {cred.key_id}: {error}', AUTH,
                        f'The key is revoked, unknown, or its operator left the allowlist. Remove it: '
                        f'{PROGRAM} --env {env} login, then {PROGRAM} --env {env} token revoke {cred.key_id} --yes', 401, error.api)
    return OpsError(f'Operator API key {cred.key_id} cannot run this operation: {error}', AUTH,
                    f'It needs a password session: {PROGRAM} --env {env} login, then re-run with --use-login', 403, error.api)


def run(ops: Ops, args, url: str):
    if args.action == 'list':
        return ops.get(KEYS_PATH)
    if args.action == 'create':
        return create(ops, args, url)
    return revoke(ops, args, url)


def create(ops: Ops, args, url: str) -> dict:
    account = keychain.origin(url)
    item = {'service': keychain.SERVICE, 'account': account}
    stored = keychain.read(account)
    if stored is not None:
        raise OpsError(f'The Keychain already holds operator API key {stored.key_id} for {account}.', INPUT,
                       f'Revoke it first: {PROGRAM} --env {args.env} token revoke {stored.key_id} --yes')
    if not args.yes:
        raise Confirm({'operation': 'create-operator-api-key', 'method': 'POST', 'path': KEYS_PATH,
                       'body': {'label': args.label}, 'keychain_item': item})
    created = ops.request('POST', KEYS_PATH, body={'label': args.label})
    key = created.pop('key')
    try:
        keychain.store(account, created['id'], key)
    except OpsError as failure:
        raise abandon(ops, args.env, account, created['id'], failure) from None
    return {**created, 'keychain_item': item}


def abandon(ops: Ops, env: str, account: str, key_id: str, failure: OpsError) -> OpsError:
    """Undo a key the Keychain did not keep: revoke the key first, then delete any local item."""
    message, hints = [str(failure)], []
    try:
        ops.request('POST', f'{KEYS_PATH}/{key_id}/revoke')
        message.append(f'Key {key_id} is revoked.')
    except (OpsError, httpx.HTTPError):
        message.append(f'Revoking key {key_id} also failed.')
        hints.append(f'Revoke it now: {PROGRAM} --env {env} token revoke {key_id} --yes')
    try:
        keychain.delete(account)
    except OpsError as exc:
        message.append(str(exc))
        if exc.remediation:
            hints.append(exc.remediation)
    return OpsError(' '.join(message), GENERAL, ' '.join(hints) or None)


def _stored_id(account: str) -> str | None:
    """The key id the Keychain holds for this origin; None when absent or unreadable."""
    try:
        stored = keychain.read(account)
    except OpsError:
        return None
    return stored.key_id if stored else None


def revoke(ops: Ops, args, url: str) -> dict:
    path = f'{KEYS_PATH}/{args.key_id}/revoke'
    if not args.yes:
        raise Confirm({'operation': 'revoke-operator-api-key', 'method': 'POST', 'path': path})
    account = keychain.origin(url)
    try:
        result = ops.request('POST', path)
    except OpsError as exc:
        # A key the API already revoked or never knew may still sit in the Keychain.
        if exc.status not in (404, 409) or _stored_id(account) != args.key_id:
            raise
        result = {'id': args.key_id, 'api_status': exc.status}
    try:
        stored = keychain.read(account)
        deleted = stored is not None and stored.key_id == args.key_id and keychain.delete(account)
    except OpsError as exc:
        raise OpsError(f'Key {args.key_id} is revoked, but the Keychain cleanup failed: {exc}', GENERAL,
                       f'Delete the item by hand: {keychain.manual_delete(account)}') from None
    return {**result, 'keychain_item_deleted': deleted}
