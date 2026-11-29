"""Joins and levels; engine_score.score_session calls derive_score for every scored dimension."""

from copy import deepcopy

from aiw_scoring.evidence import derive_evidence
from aiw_scoring.evidence_derivation import scoring_faults
from aiw_scoring.levels import derive_level
from aiw_scoring.tiers import validate_tiers


def join_items(spec, evidence, tiers=None):
    """Attach binary tier metadata and the graded item's separate hard gate."""
    definitions = {row["id"]: row for row in spec.specification["items"]}
    removed = None
    if tiers is not None:
        validate_tiers(spec, tiers)
        candidate = spec.specification["calibration"]["removal"]["item"]
        if candidate not in tiers:
            removed = candidate
    items = []
    for item in evidence["items"]:
        if item["id"] == removed:
            continue
        if item.get("kind") == "graded":
            reference = definitions[item["id"]]["hard_gate"]["tier_ref"]
            result = dict(
                id=item["id"],
                kind=item["kind"],
                points_possible=item["points_possible"],
                points_earned=item["points_earned"],
                points_unknown=item["points_unknown"],
                hard_tier=(spec.tiers if tiers is None else tiers)[reference]["tier"],
                steps=deepcopy(item["steps"]),
                acts=deepcopy(item["acts"]),
            )
        else:
            result = dict(id=item["id"], **spec.tiers[item["id"]])
            result.update(deepcopy(item))
            if tiers is not None:
                result.update(tiers[item["id"]])
        items.append(result)
    return items


def derive_score(spec, dimension, data, facts, context, *, tiers=None):
    """Produce the draft-11 cell shape from compiled rules and corrected evidence."""
    evidence = derive_evidence(spec, dimension, data, facts, context)
    items = join_items(spec, evidence, tiers)
    statuses = evidence["item_statuses"]
    if tiers is not None:
        removed = spec.specification["calibration"]["removal"]["item"]
        if removed not in tiers:
            statuses = {key: value for key, value in statuses.items() if key != removed}
    if any(item.get("tier") == "pending" for item in items):
        level = dict(
            level=None,
            score=None,
            earned=None,
            possible=None,
            lower_bound=False,
            reasons=["pending_tiers"],
        )
    else:
        level = derive_level(
            spec,
            items,
            evidence["floor"],
            scoring_faults(spec, {**evidence, **evidence.get("annotations", {})}),
            evidence["leak"],
            dimension=dimension,
            tiers=tiers,
        )
    result = dict(
        steps_version=6,
        scorer=spec.specification["revision"],
        items=items,
        item_statuses=statuses,
        floor=evidence["floor"],
        faults=evidence["faults"],
        leak=evidence["leak"],
        gates=evidence["gates"],
        cannot_assess=evidence["cannot_assess"],
        raw_answer=deepcopy(data),
        joined_answer=evidence["joined_answer"],
        record=evidence["record"],
        **level,
        **deepcopy(evidence["record"]),
        **evidence.get("annotations", {}),
    )
    if any(
        row["origin"] == "code" and row["dimension"] == dimension
        for row in spec.specification["sources"].values()
    ):
        result["code_facts"] = deepcopy(context["code_facts"])
    return result
