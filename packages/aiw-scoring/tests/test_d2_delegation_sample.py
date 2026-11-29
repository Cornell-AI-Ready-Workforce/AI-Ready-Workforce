"""Locked exclusion uses only synthetic paired sessions and the producer's row shape."""

import importlib
import json
import random
from pathlib import Path
from typing import Any

import pytest
from test_d2_local import d2

d2_arms = importlib.import_module("d2_arms")


class Frame:
    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = [dict(session_id=f"synthetic-session-{person:03d}-{task}",
                          attempt_group_id=f"synthetic-person-{person:03d}",
                          attempt_index=task, is_preview=False)
                     for person in range(140) for task in (1, 2)]

    def iter_records(self, kind: str, table: str) -> Any:
        return iter(self.rows)

    def verify(self) -> None:
        pass

    def digests(self) -> dict:
        return {}


@pytest.fixture
def synthetic_labels(tmp_path: Path) -> tuple[Frame, Path, set[str], list[str]]:
    frame = Frame()
    original = d2.paired_sample(frame, 40, d2.SEED)
    initial_people = [row["attempt_group_id"] for row in frame.rows
                      if row["session_id"] in original[::2]]
    other_people = sorted({row["attempt_group_id"] for row in frame.rows} - set(initial_people))
    locked_people = initial_people[:6] + other_people[:34]
    locked = {row["session_id"] for row in frame.rows
              if row["attempt_group_id"] in locked_people}
    records = [dict(part="locked", task1_session_id=pair[0], task2_session_id=pair[1])
               for person in locked_people
               for pair in [[row["session_id"] for row in frame.rows
                             if row["attempt_group_id"] == person]]]
    development = next(person for person in initial_people if person not in locked_people)
    development_pair = [row["session_id"] for row in frame.rows
                        if row["attempt_group_id"] == development]
    folder = tmp_path / "synthetic-labels"
    folder.mkdir()
    (folder / "reference_set.json").write_text(json.dumps(dict(people=[
        *records[:10], dict(part="development", task1_session_id=development_pair[0],
                           task2_session_id=development_pair[1]),
    ])))
    (folder / "locked_extension.json").write_text(json.dumps(dict(people=records[10:])))
    return frame, folder, locked, original


def test_locked_rows_excluded_development_retained_and_manifest_has_no_locked_ids(
    synthetic_labels: tuple, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frame, labels, locked, original = synthetic_labels
    assert d2_arms.locked_ids(labels) == locked
    chosen, counts = d2_arms.delegation_sample(frame, 40, d2.SEED, labels, d2.paired_sample)
    assert len(chosen) == len(set(chosen)) == 80
    retained = [sid for sid in original if sid not in locked]
    assert chosen[:68] == retained
    eligible = sorted({row["attempt_group_id"] for row in frame.rows
                       if row["session_id"] not in locked | set(retained)})
    replacements = random.Random(d2.SEED).sample(eligible, 6)
    expected = [row["session_id"] for person in replacements for row in frame.rows
                if row["attempt_group_id"] == person]
    assert chosen[68:] == expected
    assert counts["description_sample_locked_overlap"] == 12
    assert counts["locked_people"] == 40 and counts["locked_sessions"] == 80
    assert counts["final_locked_overlap"] == 0
    monkeypatch.setattr(d2, "Snapshot", lambda path: frame)
    monkeypatch.setattr(d2, "local_plans", lambda *args: iter(()))
    out = tmp_path / "manifest"
    d2.plan(tmp_path / "synthetic-snapshot", out, comparison="delegation", exclude_locked=labels)
    text = (out / "manifest.json").read_text()
    assert all(sid not in text for sid in locked)
    manifest = d2.load_manifest(out)
    assert manifest["chosen"] == chosen
    assert manifest["counts"]["locked_ids_sha256"] == counts["locked_ids_sha256"]
    assert len(counts["locked_ids_sha256"]) == 64
    assert set(counts) == {"locked_people", "locked_sessions", "description_sample_locked_overlap",
                           "final_locked_overlap", "locked_ids_sha256"}


@pytest.mark.parametrize("change", ["counts", "overlap", "unpaired"])
def test_bad_locked_sample_refuses_without_writing_manifest(
    synthetic_labels: tuple, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, change: str
) -> None:
    frame, folder, locked, original = synthetic_labels
    expected = "locked_counts_not_40_people_80_sessions"
    if change == "counts":
        path = folder / "locked_extension.json"
        data = json.loads(path.read_text())
        data["people"].pop()
        path.write_text(json.dumps(data))
    elif change == "overlap":
        selected_person = next(row["attempt_group_id"] for row in frame.rows
                               if row["session_id"] in locked)

        class WrongDraw:
            def sample(self, frame: list, n: int) -> list:
                return [selected_person] * n

        monkeypatch.setattr(d2_arms.random, "Random", lambda seed: WrongDraw())
        monkeypatch.setattr(d2, "paired_sample", lambda *args: original)
        expected = "final_locked_overlap_not_zero"
    else:
        frame.rows[0]["attempt_group_id"] = "synthetic-broken-pair"
        # Break one known locked person's pair, independent of the initial random draw.
        row = next(row for row in frame.rows if row["session_id"] in locked)
        row["attempt_group_id"] = "synthetic-broken-locked-pair"
        expected = "locked_people_not_paired"
    monkeypatch.setattr(d2, "Snapshot", lambda path: frame)
    out = tmp_path / "refused"
    with pytest.raises(ValueError, match=expected):
        d2.plan(tmp_path / "synthetic-snapshot", out, comparison="delegation",
                exclude_locked=folder)
    assert not (out / "manifest.json").exists()


def test_labels_are_required_and_malformed_shape_has_fixed_code(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="exclude_locked_required"):
        d2_arms.delegation_sample(Frame(), 40, d2.SEED, None, d2.paired_sample)
    (tmp_path / "reference_set.json").write_text(json.dumps(dict(rows=[])))
    with pytest.raises(ValueError, match="locked_labels_invalid"):
        d2_arms.locked_ids(tmp_path)
