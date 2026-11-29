"""Identify the source revision of a prompt capture."""

import os
from pathlib import Path
import re


class ArchiveRevisionMissing(ValueError):
    """An archive needs an explicit revision because it has no Git metadata."""


def code_sha(root: Path) -> str:
    """Read this checkout's HEAD without executing or changing git."""
    git = root / '.git'
    if not git.exists():
        supplied = os.getenv("AIW_GIT_SHA", "")
        if not re.fullmatch(r"[0-9a-f]{40}", supplied):
            raise ArchiveRevisionMissing("Set AIW_GIT_SHA to the source revision when running from an archive.")
        return supplied
    if git.is_file():
        git = (root / git.read_text().strip().removeprefix('gitdir: ')).resolve()
    head = (git / 'HEAD').read_text().strip()
    if head.startswith('ref: '):
        ref = head.removeprefix('ref: ')
        common = (git / (git / 'commondir').read_text().strip()).resolve() if (git / 'commondir').exists() else git
        if (common / ref).exists():
            head = (common / ref).read_text().strip()
        else:
            head = next(line.split()[0] for line in (common / 'packed-refs').read_text().splitlines()
                        if line.endswith(' ' + ref))
    if not re.fullmatch('[0-9a-f]{40}', head):
        raise ValueError('code_sha_unavailable')
    return head
