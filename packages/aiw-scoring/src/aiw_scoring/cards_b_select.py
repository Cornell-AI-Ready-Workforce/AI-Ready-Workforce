"""Choose the praised steps, the next step of a skill and the top tip.

S10 decisions P1 to P7 set the selection rules.
"""

from collections.abc import Mapping
from dataclasses import dataclass

TIER_RANK = {"hard": 0, "medium": 1, "easy": 2}
# PICK_RULES chains: raises an issue -> follows through -> closes every issue; opens a final
# file -> opens every final file; asks for a named check -> checks it against a source.
# Owner pick P1 B: the file-opening chain (the easier next step) comes before the source chain.
CHAINS = (("dis_8", "dis_9", "dis_10"), ("dil_6", "dil_7"), ("dil_1", "dil_9"))
# Mirror steps_af_phrases.NESTED_IN because the package cannot import apps/api.
# Starting an issue (dis_8) is a separate achievement, outside the nested pair.
PRAISE_PAIRS = {"dis_9": "dis_10", "dil_6": "dil_7", "dil_1": "dil_9"}
# The LIVE page order (apps/api fluency_framework.FRAMEWORK_SCORED_KEYS), copied on purpose:
# the package does not import apps/api. The top-tip tie-break (owner pick P2 B) reads it.
PAGE_ORDER = ("delegation", "description", "discernment", "diligence")
HAND_EDIT_STEPS = frozenset({"dis_13", "dis_14", "dil_8"})
# A tier sets the score, not how readily a person takes a step up. In Study 1 (233 people,
# Draft 16 grades) people who got feedback after missing a step on Task 1 showed it on Task 2
# most often in this order. del_10 waits for the AI to report a finding, so it comes last.
LEARNABLE_ORDER = (
    "del_6", "del_9", "del_11", "del_10",
    "dis_1", "dis_12", "dis_4", "dis_3", "dis_2",
)
# The person can take this step only after the AI fails at a step, so no tip names it.
NEEDS_AI_FAILURE = frozenset({"del_5"})


@dataclass(frozen=True)
class Step:
    step_id: str
    answer: str
    acts: tuple[str, ...]
    tier: str | None  # None for a fault step


def _tier_rank(step: Step) -> int:
    assert step.tier is not None
    return TIER_RANK[step.tier]


def pick_did_well(steps: list[Step]) -> list[str]:
    """Pick up to three credited steps, hardest first, in rubric order within each tier."""
    yes = [step for step in steps if step.answer == "yes" and step.tier is not None]
    ranked = [step.step_id for step in sorted(yes, key=_tier_rank)]
    acts = {step.step_id: set(step.acts) for step in yes}
    # With more than one act the writer can cite a different example for each line.
    nested = {
        weak: strong
        for weak, strong in PRAISE_PAIRS.items()
        if weak in acts and len(acts[weak]) == 1 and acts[weak] == acts.get(strong)
    }
    # Reserve each pair's first slot for its stronger step, then display in rubric rank.
    picked = list(dict.fromkeys(nested.get(key, key) for key in ranked))[:3]
    return sorted(picked, key=ranked.index)


def pick_next_step(steps: list[Step], *, any_time: bool) -> str | None:
    """A confirmed disclosure or level-limiting fault, then the next step on a started chain,
    then the first miss in LEARNABLE_ORDER, then the easiest miss. Only medium any-time
    Description tips override rubric order. A step in NEEDS_AI_FAILURE is never the tip."""
    faults = [step.step_id for step in steps if step.tier is None and step.answer == "no"]
    for priority in ("dil_10", "dil_5"):
        if priority in faults:
            return priority
    if faults:
        return faults[0]
    answers = {step.step_id: step.answer for step in steps}
    for chain in CHAINS:
        for earlier, later in zip(chain, chain[1:], strict=False):
            if answers.get(earlier) == "yes" and answers.get(later) == "no":
                return later
    missed = [
        step for step in steps
        if step.answer == "no" and step.tier is not None
        and step.step_id not in HAND_EDIT_STEPS | NEEDS_AI_FAILURE
    ]
    if not missed:
        return None
    names = {step.step_id for step in missed}
    learnable = next((key for key in LEARNABLE_ORDER if key in names), None)
    if learnable:
        return learnable
    first = max(missed, key=_tier_rank)
    priority = ("des_16", "des_20", "des_6", "des_3")
    if any_time and first.tier == "medium" and first.step_id in priority:
        medium = {step.step_id for step in missed if step.tier == "medium"}
        return next(key for key in priority if key in medium)
    return first.step_id


def top_tip(levels: Mapping, next_steps: Mapping, faults: Mapping) -> str | None:
    """Privacy first, then the dimension with the lowest level that has a next step.
    Owner pick P2 B: on a tie, a fault wins. Page order breaks the rest. ``faults`` maps each
    dimension to True when its next step is a fault."""
    if next_steps.get("diligence") in ("dil_10", "dil_5"):
        return "diligence"
    named = [dim for dim in PAGE_ORDER if next_steps.get(dim) is not None]
    return min(named, key=lambda dim: (levels[dim], not faults[dim])) if named else None
