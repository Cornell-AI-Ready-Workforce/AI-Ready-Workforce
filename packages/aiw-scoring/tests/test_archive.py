import hashlib
import json
import zipfile

import pytest

from aiw_scoring.archive import Snapshot, SnapshotError


def test_verify_accepts_intact_snapshot(snapshot_dir):
    Snapshot(snapshot_dir).verify()


def test_verify_rejects_changed_archive(snapshot_dir):
    with zipfile.ZipFile(snapshot_dir / "raw.zip", "a") as archive:
        archive.writestr("extra.txt", "x")
    with pytest.raises(SnapshotError, match="raw.zip sha256"):
        Snapshot(snapshot_dir).verify()


def test_verify_rejects_wrong_pin(snapshot_dir):
    digests = json.loads((snapshot_dir / "sha256.json").read_text())["sha256"]
    pin = {"raw": digests["raw.zip"], "derived": "0" * 64}
    with pytest.raises(SnapshotError, match="pin"):
        Snapshot(snapshot_dir).verify(pin)


def test_verify_rejects_member_checksum_mismatch(snapshot_dir):
    path = snapshot_dir / "derived.zip"
    with zipfile.ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    members["records/scores.jsonl"] = b'{"session_id": "tampered"}\n'
    with zipfile.ZipFile(path, "w") as archive:
        for name, body in members.items():
            archive.writestr(name, body)
    digests = json.loads((snapshot_dir / "sha256.json").read_text())
    digests["sha256"]["derived.zip"] = hashlib.sha256(path.read_bytes()).hexdigest()
    (snapshot_dir / "sha256.json").write_text(json.dumps(digests))
    with pytest.raises(SnapshotError, match="checksum mismatch"):
        Snapshot(snapshot_dir).verify()
