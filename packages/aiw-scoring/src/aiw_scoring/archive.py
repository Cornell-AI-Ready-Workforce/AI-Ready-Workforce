"""Read one research snapshot: a folder with raw.zip, derived.zip and sha256.json."""

import hashlib
import json
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from aiw_scoring.engine_packet import Row, SessionRecords, Task1Context
from aiw_scoring.packets import SEED_REASONS, load_traces

KINDS = ("raw", "derived")


class SnapshotError(RuntimeError):
    pass


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class Snapshot:
    path: Path

    @property
    def id(self) -> str:
        return self.path.name

    def archive_path(self, kind: str) -> Path:
        if kind not in KINDS:
            raise SnapshotError(f"unknown archive kind {kind!r}")
        return self.path / f"{kind}.zip"

    def digests(self) -> dict[str, str]:
        """Archive digests recorded by the export task."""
        manifest = self.path / "sha256.json"
        if not manifest.exists():
            raise SnapshotError(f"{manifest} is missing")
        return json.loads(manifest.read_text())["sha256"]

    def manifest(self, kind: str) -> dict[str, Any]:
        with zipfile.ZipFile(self.archive_path(kind)) as archive:
            return json.loads(archive.read("manifest.json"))

    def verify(self, pinned: dict[str, str] | None = None) -> None:
        """Check archive digests, the optional pin, and every member checksum."""
        recorded = self.digests()
        for kind in KINDS:
            name = f"{kind}.zip"
            actual = _sha256_file(self.archive_path(kind))
            if actual != recorded.get(name):
                raise SnapshotError(f"{name} sha256 {actual} does not match sha256.json")
            if pinned is not None and actual != pinned.get(kind):
                raise SnapshotError(f"{name} sha256 {actual} does not match the pin in study.toml")
            with zipfile.ZipFile(self.archive_path(kind)) as archive:
                manifest = json.loads(archive.read("manifest.json"))
                if manifest["export_kind"] != kind:
                    raise SnapshotError(
                        f"{name} manifest says export_kind {manifest['export_kind']!r}"
                    )
                members = set(archive.namelist()) - {"manifest.json"}
                if members != set(manifest["files"]):
                    raise SnapshotError(f"{name} members do not match its manifest")
                for member, entry in manifest["files"].items():
                    if hashlib.sha256(archive.read(member)).hexdigest() != entry["sha256"]:
                        raise SnapshotError(f"{name}:{member} checksum mismatch")
        run_ids = {self.manifest(kind)["run_id"] for kind in KINDS}
        if len(run_ids) != 1:
            raise SnapshotError(f"raw and derived archives cover different runs: {sorted(run_ids)}")

    def iter_records(self, kind: str, record_class: str) -> Iterator[dict[str, Any]]:
        with zipfile.ZipFile(self.archive_path(kind)) as archive:
            with archive.open(f"records/{record_class}.jsonl") as handle:
                for line in handle:
                    if line.strip():
                        yield json.loads(line)

    def records(self, kind: str, record_class: str) -> list[dict[str, Any]]:
        return list(self.iter_records(kind, record_class))


def _participants(snapshot: Snapshot) -> dict[str, Row]:
    # tables.build_sessions keys person (attempt_group_id) and task (attempt_index) by these
    # rows; it builds a whole session table, so this reads the rows with the same filter.
    rows: dict[str, Row] = {}
    for row in snapshot.iter_records("raw", "participants"):
        if row["session_id"] and not row["is_preview"]:
            if row["session_id"] in rows:
                raise ValueError("session_participant_not_unique")
            rows[row["session_id"]] = row
    return rows


def _records(
    snapshot: Snapshot, participants: dict[str, Row], session_ids: Iterable[str]
) -> dict[str, SessionRecords]:
    session_ids = list(dict.fromkeys(session_ids))
    if any(sid not in participants for sid in session_ids):
        raise ValueError("session_participant_missing")
    return {
        sid: SessionRecords(
            session_id=sid,
            task=participants[sid]["attempt_index"],
            person_key=participants[sid]["attempt_group_id"],
            sessions=[trace.session] if trace.session is not None else [],
            events=trace.events,
            workspace_messages=list(trace.messages.values()),
            artifacts=list(trace.artifacts.values()),
            artifact_revisions=list(trace.revisions.values()),
            changesets=list(trace.changesets.values()),
            workspace_context_items=list(trace.context_items.values()),
        )
        for sid, trace in load_traces(snapshot, session_ids).items()
    }


def records_from_snapshot(snapshot_dir: Path | str, session_id: str) -> SessionRecords:
    """One session's rows, read with packets.load_traces."""
    snapshot = Snapshot(Path(snapshot_dir))
    return _records(snapshot, _participants(snapshot), [session_id])[session_id]


def _served_report(rows: list[Row]) -> Row | None:
    """The session_record of the Task 1 report people saw.

    One row is that report. With more rows (score versions), each row needs a bool "served"
    flag and exactly 1 row has served true.
    """
    if len(rows) == 1:
        return rows[0]["session_record"]
    if any(not isinstance(row.get("served"), bool) for row in rows):
        raise ValueError("task1_report_served_flag_invalid")
    served = [row for row in rows if row["served"]]
    if len(served) != 1:
        raise ValueError("task1_report_served_not_unique")
    return served[0]["session_record"]


def packet_inputs_from_snapshot(
    snapshot_dir: Path | str, session_ids: Iterable[str], cohort: Iterable[str]
) -> dict[str, tuple[SessionRecords, Task1Context | None]]:
    """Records and Task 1 context per session, read in one pass the way
    study1_rescore_build.build read them.

    `cohort` is every session the build loaded as eligible. The mask seeds come from the
    cohort and from the Task 1 session of each cohort Task 2 person with exactly 1 Task 1
    session. Each Task 2 session in `session_ids` needs exactly 1 Task 1 session. The Task 1
    report is the served derived scores row (_served_report).
    """
    snapshot = Snapshot(Path(snapshot_dir))
    participants = _participants(snapshot)
    firsts: dict[str, list[str]] = defaultdict(list)
    for sid, row in participants.items():
        if row["attempt_index"] == 1:
            firsts[row["attempt_group_id"]].append(sid)

    def partner(sid: str) -> str | None:
        row = participants.get(sid)
        found = firsts[row["attempt_group_id"]] if row and row["attempt_index"] == 2 else []
        return found[0] if len(found) == 1 else None

    session_ids = list(dict.fromkeys(session_ids))
    if any(sid not in participants for sid in session_ids):
        raise ValueError("session_participant_missing")
    partners = {sid: partner(sid) for sid in session_ids if participants[sid]["attempt_index"] == 2}
    if None in partners.values():
        raise ValueError("task1_session_not_unique")
    cohort = set(cohort)
    seed_sessions = cohort | {first for sid in cohort if (first := partner(sid))}
    records = _records(
        snapshot, participants,
        [*session_ids, *cast(Iterable[str], partners.values()), *sorted(seed_sessions)]
    )
    seeds = [
        row
        for sid in sorted(seed_sessions)
        for row in records[sid].artifact_revisions
        if row["creation_reason"] in SEED_REASONS
    ]
    wanted = set(partners.values())
    scores: dict[str, list[Row]] = defaultdict(list)
    for row in snapshot.iter_records("derived", "scores"):
        if row["session_id"] in wanted:
            scores[row["session_id"]].append(row)
    reports = {sid: _served_report(rows) for sid, rows in scores.items()}
    chats: dict[str, list[Row]] = defaultdict(list)
    for row in snapshot.iter_records("derived", "feedback_chat_messages"):
        if row["session_id"] in wanted:
            chats[row["session_id"]].append(row)
    result: dict[str, tuple[SessionRecords, Task1Context | None]] = {}
    for sid in session_ids:
        first = partners.get(sid)
        context = None
        if first is not None:
            context = Task1Context(reports.get(first), chats[first], records[first], seeds)
        result[sid] = (records[sid], context)
    return result
