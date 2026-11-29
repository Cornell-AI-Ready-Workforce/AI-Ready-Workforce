"""Byte digests with no manifest or third-party imports, for the engine closure."""

import hashlib


def digest(raw):
    return hashlib.sha256(raw).hexdigest()
