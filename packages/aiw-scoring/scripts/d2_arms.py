"""Comparison units, locked sample admission and Delegation retry bookkeeping."""

import json
import random
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import scripts.aiw_ops  # noqa: F401 (registers the builder's aiw_ops_lib import path)
from d2_evidence import read_json, write_json

# isort: split
from scripts.build_library_unit import repin_engine
from scripts.build_recovery_day_unit import recovery_day_unit

from aiw_scoring.engine_api import compile_unit, library_choice_for
from aiw_scoring.hashes import digest
from aiw_scoring.library import library_root, load_snapshot
from aiw_scoring.step_scorer_start import provenance

ARMS = ("score-cut", "library-cut")
PASSES = {"A": "score-cut", "B": "score-cut", "library-cut": "library-cut"}
DIMENSIONS = ("description", "delegation", "discernment", "diligence")


@dataclass(frozen=True)
class Comparison:
    dimension: str
    removed: frozenset[str]
    label: str
    snapshot: str

    @property
    def skipped(self) -> tuple[str, ...]:
        return tuple(dim for dim in DIMENSIONS if dim != self.dimension)


COMPARISONS = {
    "description": Comparison("description", frozenset({"des_3", "des_11"}),
                              "recovery_day_v1", "s1"),
    "delegation": Comparison("delegation", frozenset({"del_5"}), "recovery_day_v2", "s2"),
}


def comparison_for(name: str) -> Comparison:
    if name not in COMPARISONS:
        raise ValueError("comparison_unknown")
    return COMPARISONS[name]


def source_receipt() -> dict:
    receipt = provenance()
    root = Path(__file__).parent
    for key, name in (("runner", "d2_local"), ("evidence", "d2_evidence"),
                      ("report", "d2_report"), ("d2_arms", "d2_arms"),
                      ("d2_delegation_report", "d2_delegation_report")):
        receipt[f"{key}_sha256"] = digest((root / f"{name}.py").read_bytes())
    return receipt


def units(comparison: str = "description") -> dict:
    config = comparison_for(comparison)
    full = recovery_day_unit(config.label)
    texts, rubric, binding = full["files"], full["rubric"], full["binding"]
    original = compile_unit(texts, rubric, binding)
    choice = library_choice_for(original)
    document = json.loads(texts[rubric])
    if comparison == "delegation":
        document["library"] = choice
        repin_engine(document)
        choice = document["library"]
    if Path(choice["snapshot"]["file"]).stem != config.snapshot:
        raise ValueError(f"library_snapshot_not_{config.snapshot}")
    if comparison == "delegation":
        snapshot = load_snapshot("s2")
        pin = choice["snapshot"]
        if (pin["block"] != "document"
                or pin["sha256"] != digest((library_root() / "snapshots/s2.json").read_bytes())
                or any(value != snapshot["items"][key] for key, value in choice["items"].items())):
            raise ValueError("library_s2_pin_mismatch")
    choice["items"] = {key: value for key, value in choice["items"].items()
                       if key not in config.removed}
    result = {}
    for arm in ARMS:
        document = json.loads(texts[rubric])
        document.update({"exclude_items": sorted(config.removed)} if arm == "score-cut"
                        else {"library": choice})
        result[arm] = dict(files={**texts, rubric: json.dumps(document)},
                           rubric=rubric, binding=binding)
    if comparison == "delegation":
        result["full"] = dict(files=texts, rubric=rubric, binding=binding)
    return result


def locked_ids(folder: Path) -> set[str]:
    locked: set[str] = set()
    try:
        for name in ("reference_set.json", "locked_extension.json"):
            rows = read_json(folder / name)["people"]
            if not isinstance(rows, list):
                raise ValueError("locked_labels_invalid")
            for row in rows:
                if row["part"] != "locked":
                    continue
                pair = [row[f"task{task}_session_id"] for task in (1, 2)]
                if (any(not isinstance(sid, str) or not sid for sid in pair)
                        or len(set(pair)) != 2 or locked.intersection(pair)):
                    raise ValueError("locked_labels_invalid")
                locked.update(pair)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("locked_labels_invalid") from exc
    return locked


def locked_people(snapshot, locked: set[str]) -> int:
    people: dict[str, set[str]] = defaultdict(set)
    for row in snapshot.iter_records("raw", "participants"):
        if row["session_id"] in locked and row.get("attempt_group_id"):
            people[row["attempt_group_id"]].add(row["session_id"])
    if any(len(sessions) != 2 for sessions in people.values()):
        raise ValueError("locked_people_not_paired")
    if set().union(*people.values()) != locked:
        raise ValueError("locked_sessions_not_in_snapshot")
    return len(people)


def delegation_sample(snapshot, people: int, seed: int, folder: Path | None,
                      description_sample) -> tuple[list[str], dict]:
    if folder is None:
        raise ValueError("exclude_locked_required")
    locked = locked_ids(folder)
    count = locked_people(snapshot, locked)
    if len(locked) != 80 or count != 40:
        raise ValueError("locked_counts_not_40_people_80_sessions")
    original = description_sample(snapshot, people, seed)
    # Repeat the frame to keep Description sampling unchanged while drawing replacements.
    scored = {row["session_id"] for row in snapshot.iter_records("derived", "scores")}
    pairs: dict[str, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
    for row in snapshot.iter_records("raw", "participants"):
        if (not row["is_preview"] and row["session_id"] in scored
                and row.get("attempt_group_id") and row.get("attempt_index") in (1, 2)):
            pairs[row["attempt_group_id"]][row["attempt_index"]].append(row["session_id"])
    eligible = {person: [tasks[t][0] for t in (1, 2)] for person, tasks in pairs.items()
                if all(len(tasks[t]) == 1 for t in (1, 2))}
    retained = [sid for offset in range(0, len(original), 2)
                if not locked.intersection(original[offset:offset + 2])
                for sid in original[offset:offset + 2]]
    frame = sorted(person for person, sessions in eligible.items()
                   if not locked.intersection(sessions)
                   and not set(retained).intersection(sessions))
    needed = people - len(retained) // 2
    if len(frame) < needed:
        raise ValueError("not_enough_unlocked_paired_people")
    replacements = random.Random(seed).sample(frame, needed)
    chosen = retained + [sid for person in replacements for sid in eligible[person]]
    overlap = len(set(chosen).intersection(locked))
    if overlap:
        raise ValueError("final_locked_overlap_not_zero")
    counts = dict(locked_people=count, locked_sessions=len(locked),
                  description_sample_locked_overlap=len(set(original).intersection(locked)),
                  final_locked_overlap=overlap,
                  locked_ids_sha256=digest(json.dumps(sorted(locked)).encode()))
    return chosen, counts


def begin_run(out: Path) -> bool:
    path = out / "delegation-runs.json"
    previous = read_json(path)["invocations"] if path.exists() else 0
    if previous < 3:
        write_json(path, dict(invocations=previous + 1))
    return previous < 3


def begin_retry(out: Path, sid: str, name: str) -> list[str]:
    target = out / "results" / sid / f"{name}.json"
    if not target.exists():
        return []
    result = read_json(target)
    codes = result.get("earlier_failure_codes", [])
    if not result.get("retry_pending"):
        codes = [*codes, result["failure"]]
        root = out / "calls" / sid / name
        if root.exists():
            root.rename(root.with_name(f"{name}.failed-{len(codes)}"))
        # A failed pass starts fresh; older stopped replies already exhausted its budget.
        for marker in root.parent.glob(f"{name}.stopped-*/replay.json"):
            marker.rename(marker.with_name("replay-consumed.json"))
        write_json(target, dict(cell=None, failure=None, stages=[], retry_pending=True,
                                earlier_failed_tries=len(codes), earlier_failure_codes=codes))
    return codes
