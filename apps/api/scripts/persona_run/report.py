"""Compare independent evidence checks with the live judge, by task and item."""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import mean
from tempfile import NamedTemporaryFile

VERSION = "persona_run_v2"
EFFORT = "xhigh"
RESULT = "participant-check.json"
SINGLE = "participant-check.single.json"
FAILED_FLEET = "participant-check.failed.json"
FAILED_FOLLOW_UP = "participant-check.follow-up.json"


@dataclass(frozen=True)
class Persona:
    skill: str
    style: str
    repeat: int

    def plans(self, tier: str) -> bool:
        return tier in {
            "strong": {"easy", "medium", "hard"},
            "average": {"easy", "medium"},
            "weak": {"easy"},
        }[self.skill]


PLAN = tuple(
    Persona(skill, style, repeat)
    for skill in ("strong", "average", "weak")
    for repeat in range(1, 3 if skill == "strong" else 2)
    for style in ("terse", "wordy")
)
FOLLOW_UP = tuple(Persona("strong", style, 3) for style in ("terse", "wordy"))


def check_rows(rows, plan, tasks, model):
    expected = [(persona, task) for persona in plan for task in tasks]
    for row, (persona, task) in zip(rows, expected, strict=True):
        if row["task"] != task or row["player_model"] != model or not asdict(persona).items() <= row.items():
            raise ValueError("previous_plan_mismatch")


def prior_sessions(bundle: Path, digest: str, tasks: list[int], model: str) -> list[dict]:
    prior = json.loads((bundle.parent / RESULT).read_text())
    if (prior["bundle_digest"] != digest or prior["checker_version"] != VERSION
            or prior["reasoning_effort"] != {"player": EFFORT, "review": EFFORT}
            or prior["status"] != "findings"
            or not any(row["kind"] == "item_never_earned" for row in prior["findings"])):
        raise ValueError("no_matching_findings")
    check_rows(prior["sessions"], PLAN, tasks, model)
    return prior["sessions"]


def resume(bundle: Path, digest: str, tasks: list[int], model: str, plan: tuple) -> tuple[list, tuple]:
    follow_up = plan == FOLLOW_UP
    base = prior_sessions(bundle, digest, tasks, model) if follow_up else []
    path = bundle.parent / (FAILED_FOLLOW_UP if follow_up else RESULT)
    if not path.exists() or len(plan) == 1:
        return base, plan
    saved = json.loads(path.read_text())
    if not follow_up and saved["status"] != "failed":
        retry = bundle.parent / FAILED_FLEET
        if not retry.exists():
            return base, plan
        # A follow-up extends the same fleet. A replacement fleet has new session IDs.
        first_session = saved["sessions"][0]["session_id"]
        saved = json.loads(retry.read_text())
        if saved["previous_fleet_first_session_id"] != first_session:
            return base, plan
    if (saved["status"] != "failed" or saved["bundle_digest"] != digest or saved["checker_version"] != VERSION
            or saved["sessions"][:len(base)] != base):
        return base, plan
    if saved["reasoning_effort"] != {"player": EFFORT, "review": EFFORT}:
        raise ValueError("previous_effort_mismatch")
    completed = saved["sessions"][len(base):]
    count = len(completed) // len(tasks)
    check_rows(completed, plan[:count], tasks, model)
    return saved["sessions"], plan[count:]


class InvalidReview(ValueError):
    pass


def validate_review(observed: object, items: dict) -> dict:
    if not isinstance(observed, dict) or observed.keys() != items.keys():
        raise InvalidReview("item_coverage")
    if any(value not in ("yes", "no", "cannot_assess") for value in observed.values()):
        raise InvalidReview("review_status")
    return observed


def match(persona: Persona, task: int, planned: set[str], observed: dict, judged: dict) -> dict:
    validate_review(observed, judged)
    if not judged or not planned <= judged.keys():
        raise ValueError("item_coverage")
    if set(judged.values()) - {"yes", "no", "not_applicable", "cannot_assess", "not_assessed"}:
        raise ValueError("judge_status")
    chances = {key for key, status in judged.items() if status in {"yes", "no"}}
    earned = {key for key in chances if judged[key] == "yes"}
    missed = (planned & chances) - earned
    return {
        **asdict(persona), "task": task, "planned": sorted(planned),
        "judged": judged, "observed": observed,
        "excluded": {key: status for key, status in judged.items() if key not in chances},
        "earned": sorted(earned), "earned_without_plan": sorted(earned - planned),
        "persona_skipped": sorted(key for key in missed if observed[key] == "no"),
        "judge_did_not_credit": sorted(key for key in missed if observed[key] == "yes"),
        "unresolved": sorted(key for key in missed if observed[key] == "cannot_assess"),
    }


def summarize(rows: list[dict], key: str) -> dict:
    eligible = [row for row in rows if key not in row["excluded"]]
    strong = [row for row in eligible if row["skill"] == "strong" and key in row["planned"]]
    weak = [row for row in eligible if row["skill"] == "weak" and key not in row["planned"]]
    strong_hits = sum(key in row["earned"] for row in strong)
    weak_hits = sum(key in row["earned"] for row in weak)
    earned = sum(key in row["earned"] for row in eligible)
    unplanned = sum(key in row["earned_without_plan"] for row in eligible)
    outcome = "earned" if earned else "never_earned"
    if not eligible:
        outcome = "no_chance"
    if unplanned:
        outcome = "earned_without_plan"
    return {
        "outcome": outcome, "chances": len(eligible), "earned": earned, "earned_without_plan": unplanned,
        "strong_chances": len(strong), "strong_earned": strong_hits,
        "weak_unplanned_chances": len(weak), "weak_unplanned_earned": weak_hits,
        "persona_skipped": sum(key in row["persona_skipped"] for row in strong),
        "judge_did_not_credit": sum(key in row["judge_did_not_credit"] for row in strong),
        "unresolved": sum(key in row["unresolved"] for row in strong),
    }


def receipt(digest: str, sessions: list[dict], failures: list[dict]) -> dict:
    findings = [{"kind": "run_failure", **failure} for failure in failures]
    tasks = {}
    averages = {}
    for task in sorted({row["task"] for row in sessions}):
        rows = [row for row in sessions if row["task"] == task]
        items = tasks[str(task)] = {}
        means = averages[str(task)] = {}
        for skill in ("weak", "average", "strong"):
            counts = [len(row["earned"]) for row in rows if row["skill"] == skill]
            means[skill] = mean(counts) if counts else None
        for key in rows[0]["judged"]:
            item = items[key] = summarize(rows, key)
            if failures:
                continue
            if item["strong_chances"] and not item["strong_earned"]:
                findings.append({"kind": "item_never_earned", "item_id": key, "task": task})
            if item["weak_unplanned_earned"] == 2:
                findings.append({"kind": "item_earned_without_plan", "item_id": key, "task": task})
    return {
        "bundle_digest": digest, "checker_version": VERSION,
        "reasoning_effort": {"player": EFFORT, "review": EFFORT},
        "no_chance": sum(item["outcome"] == "no_chance" for items in tasks.values() for item in items.values()),
        "status": "failed" if failures else "findings" if findings else "pass",
        "findings": findings, "items": tasks, "mean_items_earned": averages, "sessions": sessions,
    }


def write(bundle: Path, result: dict, *, single: bool = False, follow_up: bool = False) -> None:
    path = bundle.parent / (SINGLE if single else RESULT)
    if not single and result["status"] == "failed":
        if follow_up:
            path = bundle.parent / FAILED_FOLLOW_UP
        elif path.exists():
            previous = json.loads(path.read_text())
            if previous["status"] != "failed":
                path = bundle.parent / FAILED_FLEET
                result = {**result, "previous_fleet_first_session_id": previous["sessions"][0]["session_id"]}
    # Replace the sibling atomically. Never follow an existing receipt symlink into a bundle.
    data = json.dumps(result, indent=2, allow_nan=False) + "\n"
    with NamedTemporaryFile("w", dir=bundle.parent, delete=False) as stream:
        stream.write(data)
    Path(stream.name).replace(path)
