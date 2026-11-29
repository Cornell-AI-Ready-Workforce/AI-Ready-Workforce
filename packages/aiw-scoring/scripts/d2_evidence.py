"""Private D2 evidence storage and durable send reservations."""

import base64
import json
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from aiw_scoring.engine_api import Response, Transport, TransportError
from aiw_scoring.hashes import digest
from aiw_scoring.saved_inputs import safe_path
from aiw_scoring.step_scorer_io import outside_git
from aiw_scoring.step_scorer_io import write_json as atomic_json


def private_dir(path: Path) -> None:
    safe_path(path)
    outside_git(path)
    if not path.parent.exists():
        private_dir(path.parent)
    path.mkdir(mode=0o700, exist_ok=True)
    path.chmod(0o700)


def write_json(path: Path, value: Any) -> None:
    private_dir(path.parent)
    atomic_json(safe_path(path), value)


def read_json(path: Path) -> Any:
    return json.loads(safe_path(path).read_bytes())


def normalized(body: dict) -> dict:
    # Each send has a fresh nonce; it must not change the request equality proof.
    return {**body, "metadata": {**body["metadata"], "nonce": "d2"}}


def request_hashes(body: dict) -> str:
    return digest(json.dumps(normalized(body), allow_nan=False).encode())


class UnfinishedSend(ValueError):
    def __init__(self, folders: list[Path]) -> None:
        self.folders = [str(folder) for folder in folders]
        code = f"unfinished_send_requires_review:{len(folders)}:"
        super().__init__(code + ";".join(self.folders))


def unfinished_sends(out: Path) -> None:
    folders = []
    for path in sorted(out.glob("calls/*/*/*/reply.json")):
        if not {"reply", "error"}.intersection(read_json(path)):
            folders.append(path.parent)
    if folders:
        raise UnfinishedSend(folders)


class RecordedTransport:
    """Reserve each send and persist its reply before inspecting any reply metadata."""

    def __init__(self, root: Path, inner: Transport) -> None:
        self.root = root
        self.inner = inner
        self.cursor = 0
        self.replay_root = None
        self.replay_calls = 0
        stopped = list(root.parent.glob(f"{root.name}.stopped-*"))
        if stopped:
            latest = max(stopped, key=lambda path: int(path.name.rsplit("-", 1)[1]))
            marker = latest / "replay.json"
            if marker.exists():
                self.replay_root = latest
                self.replay_calls = read_json(marker)["calls"]

    def send(self, body: bytes) -> Response | TransportError:
        self.cursor += 1
        directory = self.root / str(self.cursor)
        fingerprint = request_hashes(json.loads(body))
        saved = directory / "reply.json"
        if not saved.exists() and self.replay_root is not None and self.cursor <= self.replay_calls:
            source = self.replay_root / str(self.cursor) / "reply.json"
            record = read_json(source)
            record["replayed_from"] = record.get("replayed_from", str(source))
            write_json(saved, record)
        if saved.exists():
            record = read_json(saved)
            if record["request_sha256"] != fingerprint:
                raise ValueError("resume_request_changed")
            if not {"reply", "error"}.intersection(record):
                raise UnfinishedSend([directory])
        else:
            write_json(saved, {"request_sha256": fingerprint})
            started = time.monotonic()
            reply = self.inner.send(body)
            if isinstance(reply, Response):
                payload = dict(
                    status=reply.status,
                    body=base64.b64encode(reply.body).decode(),
                    headers=dict(reply.headers),
                )
                record = dict(reply=payload, served_model=None)
            else:
                record = dict(error=asdict(reply), served_model=None)
            record.update(request_sha256=fingerprint, elapsed_seconds=time.monotonic() - started)
            write_json(saved, record)
            if isinstance(reply, Response):
                try:
                    envelope = json.loads(reply.body)
                except ValueError:
                    envelope = None
                if isinstance(envelope, dict):
                    record["served_model"] = envelope.get("model")
                    write_json(saved, record)
        record = read_json(saved)
        if "error" in record:
            return TransportError(**record["error"])
        value = record["reply"]
        return Response(value["status"], base64.b64decode(value["body"]), value["headers"])
