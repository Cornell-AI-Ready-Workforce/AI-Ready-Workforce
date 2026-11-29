"""Private lab writers: owner-only directories and atomic file replacement."""

import json
import os
from pathlib import Path
import tempfile

from .errors import LabError


def private_dir(path: Path):
    # Both arms share these parents, so another writer may create a directory first.
    if not path.parent.is_dir():
        private_dir(path.parent)
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        if not path.is_dir():
            raise
    os.chmod(path, 0o700)


def write_json(path: Path, value):
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def write_text(path: Path, value: str):
    private_dir(path.parent)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def freeze_path(directory: Path, case_id: str, production_sha: str, input_sha: str) -> Path:
    return directory / f"{case_id}-{production_sha[:12]}-{input_sha[:12]}.json"


def freeze_cached(path: Path, identity: dict, freeze):
    if path.exists():
        cached = json.loads(path.read_text())
        if cached["identity"] != identity:
            raise LabError("freeze_cache_mismatch")
        return cached["frozen"]
    frozen = freeze()
    write_json(path, {"identity": identity, "frozen": frozen})
    return frozen
