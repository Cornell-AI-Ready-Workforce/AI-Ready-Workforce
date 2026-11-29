"""A stand-in for /usr/bin/security, so aiw_ops tests never touch the real Keychain."""

import shlex
import subprocess

from scripts import aiw_ops  # noqa: F401  (puts aiw_ops_lib on sys.path)
from aiw_ops_lib import keychain


class FakeSecurity:
    def __init__(self):
        self.items: dict[tuple[str, str], str] = {}
        self.commands: list[str] = []  # command names only; never the stdin that carries the key
        self.exit_codes: dict[str, int] = {}  # command name -> forced exit status
        self.drop_writes = False

    def __call__(self, *args, stdin=None):
        if args == ('-i',):
            command = shlex.split(stdin)
            self.commands.append(command[0])
            item = (command[command.index('-s') + 1], command[command.index('-a') + 1])
            if not self.drop_writes:
                self.items[item] = command[command.index('-w') + 1]
            # Interactive mode exits 0 even when its command fails.
            return subprocess.CompletedProcess(args, 0, '', '')
        name = args[0]
        self.commands.append(name)
        item = (args[args.index('-s') + 1], args[args.index('-a') + 1])
        if name in self.exit_codes:
            return subprocess.CompletedProcess(args, self.exit_codes[name], '', 'security: forced failure')
        if item not in self.items:
            return subprocess.CompletedProcess(args, keychain.ITEM_NOT_FOUND, '', 'security: item not found')
        if name == 'find-generic-password':
            return subprocess.CompletedProcess(args, 0, self.items[item] + '\n', '')
        del self.items[item]
        return subprocess.CompletedProcess(args, 0, '', '')


def install_fake_keychain(monkeypatch, available=True) -> FakeSecurity:
    fake = FakeSecurity()
    monkeypatch.setattr(keychain, 'security', fake)
    monkeypatch.setattr(keychain, 'available', lambda: available)
    return fake
