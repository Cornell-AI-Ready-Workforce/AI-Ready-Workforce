"""Local lab run files for step scoring: synced JSON writes, session lists and answer paths."""

import errno
import fcntl
import json
import os
import tempfile
from pathlib import Path
from uuid import UUID


def outside_git(path: Path) -> Path:
    path = path.resolve()
    for parent in (path, *path.parents):
        if (parent / ".git").exists() or (
            (parent / "HEAD").is_file() and (parent / "objects").is_dir()
        ):
            raise ValueError("output must be outside every git checkout")
    return path


def sync_file(fd: int) -> None:
    if hasattr(fcntl, "F_FULLFSYNC"):
        try:
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            return
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOTSUP, errno.ENOSYS):
                raise
    os.fsync(fd)


def sync_directory(path: Path) -> None:
    directory = os.open(path, os.O_RDONLY)
    try:
        sync_file(directory)
    finally:
        os.close(directory)


def write_json(path: Path, data: dict) -> None:
    outside_git(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(data, file, indent=2, allow_nan=False)
            file.write("\n")
            file.flush()
            sync_file(file.fileno())
        os.replace(temporary, path)
        sync_directory(path.parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_sessions(path: Path) -> list[str]:
    sessions = []
    for line in path.read_text().splitlines():
        session = line.strip()
        if not session or session.startswith("#"):
            continue
        if str(UUID(session)) != session.lower():
            raise ValueError("sessions must contain full hyphenated UUIDs")
        if session in sessions:
            raise ValueError("duplicate session UUID")
        sessions.append(session)
    if not sessions:
        raise ValueError("sessions file is empty")
    return sessions


def answer_path(out: Path, session: str, dimension: str, repeat: int) -> Path:
    return out / "answers" / session / f"{dimension}.r{repeat}.json"
