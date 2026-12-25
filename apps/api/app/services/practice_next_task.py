"""Choose one unfinished, assigned practice task for an employee."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from hashlib import sha256
from statistics import mean

from app.schemas.score_protocols import StepsDimension, is_retired_protocol


@dataclass(frozen=True)
class PracticeAttempt:
    task_id: str
    submit_source: str | None
    scoring_protocol: str | None
    levels: Mapping[StepsDimension, int]
    practice_skill: StepsDimension | None


def practice_next_task(
    person_id: str,
    assigned: Mapping[str, Sequence[StepsDimension] | None],
    history: Sequence[PracticeAttempt],
) -> tuple[StepsDimension, str] | None:
    """The keys of assigned and each PracticeAttempt.task_id are the pinned scenario_id.

    Pass assigned unit dimensions and attempts oldest first, including the initial assessment.
    practice_skill is the sole skill of the attempt's pinned practice unit, even after removal
    from the assignment list. Use None for the initial assessment and multi-skill tasks.
    """
    skills = {task: dims[0] for task, dims in assigned.items() if dims and len(dims) == 1}
    finished = set()
    counts: Counter[StepsDimension] = Counter()
    levels: dict[StepsDimension, list[int]] = defaultdict(list)
    for attempt in history:
        if attempt.submit_source is None:
            continue
        if attempt.practice_skill is not None and attempt.task_id not in finished:
            counts[attempt.practice_skill] += 1
        finished.add(attempt.task_id)
        if attempt.submit_source == "participant" and not is_retired_protocol(attempt.scoring_protocol):
            for skill, level in attempt.levels.items():
                levels[skill].append(level)

    choices: dict[StepsDimension, list[str]] = defaultdict(list)
    for task, skill in skills.items():
        if task not in finished:
            choices[skill].append(task)
    if not choices:
        return None

    def order(kind: str, key: str) -> bytes:
        # A stable permutation per person, independent of database order and process hash seeds.
        return sha256(f"{person_id}\0{kind}\0{key}".encode()).digest()

    def rank(skill: StepsDimension) -> tuple[bool, float, int, bytes]:
        recent = levels[skill][-3:]
        # Give unmeasured skills a first round before comparing observed levels.
        return bool(recent), mean(recent) if recent else 0, counts[skill], order("skill", skill)

    skill = min(choices, key=rank)
    return skill, min(choices[skill], key=lambda task: order("task", task))
