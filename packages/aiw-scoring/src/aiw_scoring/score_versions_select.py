"""The sessions of the local score-version path.

The lab selection rule (tables.build_sessions in the private research repository):
a session is a raw participants row with a session id and is_preview false
(engine_packet reads the same rows), and it is scored when the derived scores
records hold a row for it. Only is_preview marks a session; no field marks staff
sessions.
"""

from collections.abc import Iterable
from pathlib import Path

from aiw_scoring.archive import Snapshot, _participants
from aiw_scoring.score_versions_chunks import ScoreVersionRefusal


def sessions_to_score(snapshot_dir: Path | str, imported: Iterable[str]) -> list[str]:
    """Sorted ids of the non-preview, scored sessions of the snapshot that are not in
    ``imported`` (the sessions of every score-version bundle already built)."""
    done = set(imported)
    if not all(isinstance(value, str) for value in done):
        raise ScoreVersionRefusal("score_versions_imported_invalid")
    snapshot = Snapshot(Path(snapshot_dir))
    snapshot.verify()
    participants = _participants(snapshot)
    scored = {row["session_id"] for row in snapshot.iter_records("derived", "scores")}
    return sorted(sid for sid in participants if sid in scored and sid not in done)
