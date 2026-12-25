from collections import Counter

import pytest

from app.schemas.score_protocols import LIVE_SCORING_PROTOCOL
from app.services.practice_next_task import PracticeAttempt, practice_next_task


def submitted(task, levels, *, practice_skill=None, source="participant", protocol=LIVE_SCORING_PROTOCOL):
    return PracticeAttempt(task, source, protocol, levels, practice_skill)


def test_tied_means_favor_fewer_finished_practice_tasks():
    assigned = {"a": ["description"], "b": ["description"], "c": ["delegation"]}
    history = [
        submitted("initial", {"description": 2, "delegation": 2}),
        submitted("a", {"description": 2}, practice_skill="description"),
    ]
    assert practice_next_task("person", assigned, history) == ("delegation", "c")


def test_only_assigned_single_skill_tasks_compete_even_if_another_skill_is_weaker():
    assigned = {"all": None, "pair": ["description", "delegation"], "a": ["description"]}
    history = [submitted("initial", {"description": 4, "delegation": 1})]
    assert practice_next_task("person", assigned, history) == ("description", "a")


def test_mean_uses_last_three_eligible_levels_per_skill():
    assigned = {key: ["description"] for key in ("a", "b", "c", "d")}
    assigned["e"] = ["delegation"]
    history = [
        submitted("initial", {"description": 5, "delegation": 3}),
        submitted("a", {"description": 1}, practice_skill="description"),
        submitted("b", {"description": 3}, practice_skill="description"),
        submitted("c", {"description": 4}, practice_skill="description"),
    ]
    assert practice_next_task("person", assigned, history) == ("description", "d")


def test_all_done_including_pending_score():
    assert practice_next_task("person", {"a": ["description"]}, [
        PracticeAttempt("a", "participant", None, {}, "description"),
    ]) is None


def test_false_start_leaves_task_available():
    history = [PracticeAttempt("a", None, None, {}, "description")]
    assert practice_next_task("person", {"a": ["description"]}, history) == ("description", "a")


@pytest.mark.parametrize("source,protocol", [
    ("participant", "retired"),
    ("timebox", LIVE_SCORING_PROTOCOL),
    ("autorevoke", LIVE_SCORING_PROTOCOL),
    ("run_close", LIVE_SCORING_PROTOCOL),
])
def test_unusable_level_cannot_steer_choice_or_reopen_task(source, protocol):
    assigned = {"a": ["description"], "b": ["description"], "c": ["delegation"]}
    history = [
        submitted("initial", {"description": 3, "delegation": 4}),
        submitted("a", {"description": 5}, practice_skill="description", source=source, protocol=protocol),
    ]
    assert practice_next_task("person", assigned, history) == ("description", "b")
    assert practice_next_task("person", {"a": ["description"]}, history) is None


def test_without_initial_scores_sample_each_skill_before_revisiting():
    assigned = {"a": ["description"], "b": ["description"], "c": ["delegation"]}
    history = [submitted("a", {"description": 1}, practice_skill="description")]
    assert practice_next_task("person", assigned, history) == ("delegation", "c")


def test_fixed_skill_and_task_order_does_not_depend_on_query_order():
    assigned = {"a": ["description"], "b": ["description"], "c": ["delegation"], "d": ["delegation"]}
    reordered = dict(reversed(assigned.items()))
    history = [submitted("initial", {"description": 3, "delegation": 3})]
    chosen_skills = set()
    for i in range(32):
        person = str(i)
        choice = practice_next_task(person, assigned, history)
        chosen_skills.add(choice[0])
        assert choice == practice_next_task(person, reordered, history)
        assert choice == practice_next_task(person, assigned, history)
    assert chosen_skills == {"description", "delegation"}


def test_first_task_is_balanced_across_people():
    assigned = {key: ["description"] for key in ("a", "b", "c", "d")}
    counts = Counter(practice_next_task(str(i), assigned, [])[1] for i in range(1000))
    # About three standard deviations around 250 for four equally likely choices.
    assert all(208 <= counts[key] <= 292 for key in assigned), counts


@pytest.mark.parametrize("source", ["participant", "timebox"])
def test_unassigned_finished_practice_still_counts_in_a_tie(source):
    assigned = {"b": ["description"], "c": ["delegation"]}
    history = [
        submitted("initial", {"description": 2, "delegation": 2}),
        PracticeAttempt("removed", source, None, {}, practice_skill="description"),
    ]
    for person in ("first", "second", "third"):
        assert practice_next_task(person, assigned, history) == ("delegation", "c")
