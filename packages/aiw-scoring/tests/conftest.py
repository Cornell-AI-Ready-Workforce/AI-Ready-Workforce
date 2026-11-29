import hashlib
import json
import urllib.request
import zipfile
from pathlib import Path

import pytest

RUN_ID = "run-1"
JUDGED = ("delegation", "description", "discernment", "diligence")


@pytest.fixture(autouse=True)
def no_unstubbed_http(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("tests must stub urlopen")

    monkeypatch.setattr(urllib.request, "urlopen", forbidden)


def _jsonl(rows):
    return "".join(json.dumps(row) + "\n" for row in rows).encode()


def _write_archive(path: Path, kind: str, records: dict[str, list[dict]]) -> None:
    members = {f"records/{name}.jsonl": _jsonl(rows) for name, rows in records.items()}
    manifest = {
        "export_kind": kind,
        "export_schema_version": "1.4",
        "run_id": RUN_ID,
        "generated_at": "2026-10-19T18:00:00+00:00",
        "exporter": {"app_version": "test", "git_sha": None},
        "files": {
            name: {"sha256": hashlib.sha256(body).hexdigest()} for name, body in members.items()
        },
    }
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        for name, body in members.items():
            archive.writestr(name, body)


def _participant(pid, group, task, session, submitted=True, condition="ai_feedback"):
    return {
        "id": pid,
        "attempt_group_id": group,
        "attempt_index": task,
        "session_id": session,
        "is_preview": False,
        "feedback_condition": condition,
        "participant_email": f"{pid}@example.com",
        "launched_at": "2026-10-19T10:00:00+00:00",
        "submitted_at": "2026-10-19T10:30:00+00:00" if submitted else None,
    }


def _score(session, value, made):
    """`made`: {move_id: bool}; the cards suggest every move not made, the first as the top tip."""
    missed = [move for move, done in made.items() if not done]
    return {
        "session_id": session,
        "scorer_version": "1.8.0",
        "adaptive_level": None,
        "dimension_scores": {"deliver": {"display_whole_number_out_of_5": value}},
        # The blended platform score would differ; the build reads the first judge run.
        "session_record": {
            "judges": {d: {"runs": [{"level": value}, {"level": 1}]} for d in JUDGED},
            "moves": [
                {"move_id": move, "dimension": move.split(".")[0], "made": done}
                for move, done in made.items()
            ],
            "cards": {"delegation": {"improve": [{"move_id": move} for move in missed]}},
            "top_tip": {"move_id": missed[0]},
        },
    }


def _context(session, connect_id):
    return {
        "session_id": session,
        "external_ref": {"participant_id": connect_id},
        "family_version": 4,
        "paste_count": 0,
        "paste_chars_total": 0,
        "hidden_seconds_total": 1.5,
        "blurred_count": 1,
        "participant_email": "x@example.com",
    }


@pytest.fixture
def snapshot_dir(tmp_path: Path) -> Path:
    """Person A completes both tasks; person B stops after Task 1; one preview row."""
    folder = tmp_path / "snap-1"
    folder.mkdir()
    raw = {
        "participants": [
            _participant("pa1", "A", 1, "sa1"),
            _participant("pa2", "A", 2, "sa2"),
            _participant("pb1", "B", 1, "sb1", submitted=False, condition="self_reflection"),
            {**_participant("pp1", "P", 1, "sp1"), "is_preview": True},
        ],
        "workspace_messages": [
            {
                "session_id": "sa1",
                "role": "candidate",
                "created_at": "t1",
                "body": "draft the plan",
            },
            {
                "session_id": "sa1",
                "role": "assistant",
                "created_at": "t2",
                "body": "Here is a plan",
            },
            {"session_id": "sa2", "role": "candidate", "created_at": "t3", "body": "check dates"},
        ],
        "events": [
            {
                "session_id": "sa1",
                "actor": "system",
                "event_type": "session_submitted",
                "payload": {"source": "candidate_submit"},
            },
            # sa2 reached its time limit; the last work event is 3 minutes before the deadline.
            {
                "session_id": "sa2",
                "actor": "candidate",
                "event_type": "workspace_message_appended",
                "occurred_at": "2026-10-19T10:27:00+00:00",
            },
            {
                "session_id": "sa2",
                "actor": "candidate",
                "event_type": "window_focus_changed",
                "occurred_at": "2026-10-19T10:29:00+00:00",
            },
            {
                "session_id": "sa2",
                "actor": "system",
                "event_type": "session_time_expired",
                "payload": {"deadline": "2026-10-19T10:30:00+00:00", "time_limit_minutes": 30},
            },
            {
                "session_id": "sa2",
                "actor": "system",
                "event_type": "session_submitted",
                "payload": {"source": "time_expired_freeze"},
            },
        ],
    }
    derived = {
        "participant_context": [
            _context("sa1", "C-A"),
            _context("sa2", "C-A"),
            _context("sb1", "C-B"),
        ],
        "scores": [
            _score("sa1", 2, {"delegation.a": False, "delegation.b": False, "delegation.c": True}),
            _score("sa2", 4, {"delegation.a": True, "delegation.b": False, "delegation.c": False}),
        ],
        "self_assessment_responses": [
            {"session_id": "sa1", "rating": 3, "comment": "ok", "occurred_at": "t4"},
        ],
        "self_reflection_responses": [
            {
                "session_id": "sb1",
                "occurred_at": "t5",
                "payload": {"attempt_index": 1, "did_well": "read sources", "improve_next": ""},
            },
        ],
        "reaction_responses": [{"session_id": "sa1", "payload": {"usefulness": "very"}}],
        "feedback_chat_messages": [
            {"session_id": "sa1", "role": "candidate", "created_at": "t6", "text": "why 2?"},
        ],
    }
    _write_archive(folder / "raw.zip", "raw", raw)
    _write_archive(folder / "derived.zip", "derived", derived)
    digests = {
        f"{kind}.zip": hashlib.sha256((folder / f"{kind}.zip").read_bytes()).hexdigest()
        for kind in ("raw", "derived")
    }
    (folder / "sha256.json").write_text(json.dumps({"run_id": RUN_ID, "sha256": digests}))
    return folder


ARMS = ("self_reflection", "ai_feedback", "ai_feedback_chat")


@pytest.fixture
def reference_snapshot_dir(tmp_path: Path) -> Path:
    """48 people with both tasks scored, 12 at each Task 1 level 1 to 4 (one per stratum), arms
    in turn; one more person stops after Task 1."""
    folder = tmp_path / "snap-ref"
    folder.mkdir()
    participants, events, contexts, scores = [], [], [], []
    for n in range(48):
        group, level = f"G{n:02d}", 1 + n % 4
        for task in (1, 2):
            session = f"s{n:02d}-{task}"
            participants.append(
                _participant(f"p{n:02d}-{task}", group, task, session, condition=ARMS[n % 3])
            )
            contexts.append(_context(session, f"{n:032x}"))
            scores.append(_score(session, level if task == 1 else 3, {"delegation.a": False}))
            events.append(
                {
                    "session_id": session,
                    "actor": "system",
                    "event_type": "session_submitted",
                    "payload": {"source": "candidate_submit"},
                }
            )
    participants.append(_participant("pz-1", "GZ", 1, "sz-1", submitted=False))
    contexts.append(_context("sz-1", "f" * 32))
    raw = {"participants": participants, "workspace_messages": [], "events": events}
    derived = {
        "participant_context": contexts,
        "scores": scores,
        "self_assessment_responses": [],
        "reaction_responses": [],
        "feedback_chat_messages": [],
    }
    _write_archive(folder / "raw.zip", "raw", raw)
    _write_archive(folder / "derived.zip", "derived", derived)
    return folder
