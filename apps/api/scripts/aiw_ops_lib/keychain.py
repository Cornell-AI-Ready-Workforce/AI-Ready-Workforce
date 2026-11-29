"""The operator API key in the macOS login Keychain: one item per normalized API origin.

Only /usr/bin/security touches the item. The key goes in through stdin, never argv, and no
captured output or subprocess input appears in an error.
"""

import hmac
import re
import subprocess
import sys
from dataclasses import dataclass, field
from uuid import UUID

from aiw_ops_lib.core import AUTH, GENERAL, INPUT, OpsError
from aiw_ops_lib.core import origin as origin

SECURITY = '/usr/bin/security'
SERVICE = 'aiw-ops-api-key'
ITEM_NOT_FOUND = 44  # security(1) exit status for errSecItemNotFound
KEY_FORMAT = re.compile(r'aiw_opk_[A-Za-z0-9_-]{43}')
TIMEOUT_SECONDS = 60
UNLOCK = 'Unlock the login Keychain and allow access, or pass --use-login to use the cached login.'


@dataclass(frozen=True)
class StoredKey:
    key_id: str
    key: str = field(repr=False)


def available() -> bool:
    return sys.platform == 'darwin'


def security(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    """Run security(1); a timeout or launch failure becomes an OpsError that carries no input or output."""
    try:
        return subprocess.run([SECURITY, *args], input=stdin, capture_output=True, text=True, check=False,
                              timeout=TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        raise OpsError(f'{SECURITY} {args[0]} did not finish within {TIMEOUT_SECONDS} seconds.', GENERAL) from None
    except OSError as exc:
        raise OpsError(f'{SECURITY} {args[0]} could not start ({type(exc).__name__}).', GENERAL) from None


def manual_delete(account: str) -> str:
    return f'{SECURITY} delete-generic-password -s {SERVICE} -a {account}'


def _parse(value: str) -> StoredKey | None:
    key_id, _, key = value.strip().partition(':')
    try:
        UUID(key_id)
    except ValueError:
        return None
    return StoredKey(key_id, key) if KEY_FORMAT.fullmatch(key) else None


def read(account: str) -> StoredKey | None:
    """The key stored for this origin; None only when no item exists."""
    if not available():
        return None
    try:
        result = security('find-generic-password', '-s', SERVICE, '-a', account, '-w')
    except OpsError as exc:
        raise OpsError(f'Reading the operator API key for {account} from the Keychain failed: {exc}', AUTH, UNLOCK) from None
    if result.returncode == ITEM_NOT_FOUND:
        return None
    if result.returncode != 0:
        raise OpsError(f'Reading the operator API key for {account} from the Keychain failed (security exit {result.returncode}).',
                       AUTH, UNLOCK)
    stored = _parse(result.stdout)
    if stored is None:
        raise OpsError(f'The Keychain item for {account} does not hold an operator API key.', AUTH,
                       f'Delete the item: {manual_delete(account)}')
    return stored


def store(account: str, key_id: str, key: str) -> None:
    if not available():
        raise OpsError(f'Operator API keys need the macOS Keychain; this system is {sys.platform}.', INPUT)
    # Interactive mode reads the command from stdin, so the key never appears in a process list.
    security('-i', stdin=f'add-generic-password -s {SERVICE} -a {account} -w {key_id}:{key}\n')
    # The exit status of interactive mode does not prove the item exists, so read it back.
    try:
        stored = read(account)
    except OpsError:
        stored = None
    if stored is None or stored.key_id != key_id or not hmac.compare_digest(stored.key, key):
        raise OpsError(f'The Keychain did not store operator API key {key_id} for {account}.', GENERAL)


def delete(account: str) -> bool:
    """Delete the item for this origin; False when there was none."""
    if not available():
        return False
    try:
        result = security('delete-generic-password', '-s', SERVICE, '-a', account)
    except OpsError as exc:
        raise OpsError(f'Deleting the Keychain item for {account} failed: {exc}', GENERAL,
                       f'Delete it by hand: {manual_delete(account)}') from None
    if result.returncode == ITEM_NOT_FOUND:
        return False
    if result.returncode != 0:
        raise OpsError(f'Deleting the Keychain item for {account} failed (security exit {result.returncode}).', GENERAL,
                       f'Delete it by hand: {manual_delete(account)}')
    return True
