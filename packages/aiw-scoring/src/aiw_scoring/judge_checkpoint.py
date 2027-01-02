"""Strict, text-free projection of one validated dimension and its card inputs."""

import hashlib
import json
from dataclasses import asdict

from aiw_scoring.candidates_final import uses_hand_edits
from aiw_scoring.cards_b_data import STATUSES, card_steps, focus_ref
from aiw_scoring.cards_b_prompts import load_card_prompts
from aiw_scoring.cards_b_select import TIER_RANK
from aiw_scoring.library_selection import library_choice
from aiw_scoring.score_versions_chunks import dimension_record, item_names

VERSION = 1
RECORD = frozenset({"level", "lower_bound", "yes", "medium_or_hard", "hard",
                    "item_statuses", "faults", "cannot_assess"})
FOCUS = ("del_6", "del_9", "dis_9", "dis_10")


def _selected_focus(rubric):
    contract = rubric.specification.get("derivation", {}).get("candidates_contract", {})
    return (library_choice(rubric) is not None
            or uses_hand_edits(contract.get("builder"), "discernment"))


def checkpoint_digest(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def card_assets_digest(*, any_time: bool) -> str:
    return checkpoint_digest(asdict(load_card_prompts(any_time=any_time)))


def project_dimension(dimension: str, cell: dict, *, rubric, prepared, facts) -> dict:
    value = {
        **dimension_record(cell, item_names(rubric)[dimension]),
        "card_steps": [
            dict(step_id=row.step_id, answer=row.answer, acts=list(row.acts), tier=row.tier)
            for row in card_steps(cell, rubric.tiers)
        ],
        "card_focus_refs": {step: focus_ref(step, cell, facts) for step in FOCUS
                            if step.startswith(dimension[:3] + "_")
                            and (not _selected_focus(rubric) or step in cell["item_statuses"])},
    }
    return restore_dimension(dimension, value, rubric=rubric, prepared=prepared, facts=facts)


def restore_dimension(dimension: str, value: dict, *, rubric, prepared, facts) -> dict:
    """Reject unknown keys and non-structural values before any checkpoint reaches cards."""
    names = item_names(rubric)[dimension]
    if not isinstance(value, dict) or value.keys() != RECORD | {"card_steps", "card_focus_refs"}:
        raise ValueError("steps_checkpoint_payload_invalid")
    record = dimension_record(value, names)
    if checkpoint_digest(record) != checkpoint_digest({key: value[key] for key in RECORD}):
        raise ValueError("steps_checkpoint_payload_invalid")
    acts = {row["id"] for row in prepared.parsed["trace"]}
    steps = value["card_steps"]
    if not isinstance(steps, list):
        raise ValueError("steps_checkpoint_payload_invalid")
    for row in steps:
        if (not isinstance(row, dict) or row.keys() != {"step_id", "answer", "acts", "tier"}
                or row["step_id"] not in names or row["answer"] not in STATUSES
                or row["tier"] not in (*TIER_RANK, None) or not isinstance(row["acts"], list)
                or any(not isinstance(act, str) or act not in acts for act in row["acts"])):
            raise ValueError("steps_checkpoint_payload_invalid")
    expected = {step for step in FOCUS if step.startswith(dimension[:3] + "_")
                and (not _selected_focus(rubric)
                     or step in names and step in record["item_statuses"])}
    refs = value["card_focus_refs"]
    ids = set()
    if dimension == "delegation":
        ids = {row["id"] for row in facts["open_choices"]}
    elif dimension == "discernment":
        ids = {item["id"] for group in facts.get("things_that_matter", [])
               for item in group["items"]}
        ids.update(row["id"] for row in facts.get("requirements", []))
    if (not isinstance(refs, dict) or refs.keys() != expected
            or any(ref is not None and (not isinstance(ref, str) or ref not in ids)
                   for ref in refs.values())):
        raise ValueError("steps_checkpoint_payload_invalid")
    return json.loads(json.dumps(value, allow_nan=False))
