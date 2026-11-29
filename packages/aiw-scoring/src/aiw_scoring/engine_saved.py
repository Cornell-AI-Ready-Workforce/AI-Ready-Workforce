"""Score saved raw answers with saved contexts; persist text-free comparison cells.

Run configs enumerate cells. Facts are checked against their saved receipts.
Outputs record source hashes for comparison with an independent saved rederive.
No reference-folder, packet, live API, calibration or model access is needed.
"""

import json
from pathlib import Path

from aiw_scoring.engine_cell import NOT_ASSESSED, projection
from aiw_scoring.evidence_derivation import validate_derivation_facts
from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS, load_rubric, read_json
from aiw_scoring.saved_inputs import identifier, run_facts, safe_path, safe_refusal_code
from aiw_scoring.scoring import derive_score
from aiw_scoring.step_scorer_io import outside_git


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def read(path):
    raw = safe_path(path).read_bytes()
    return read_json(raw), digest(raw)


def inventory(config):
    sessions = config["sessions"]
    if (
        not sessions
        or len(sessions) != len(set(sessions))
        or (
            len(config["dimensions"]) != len(DIMENSIONS)
            or set(config["dimensions"]) != set(DIMENSIONS)
        )
    ):
        raise ValueError("engine_saved_inventory")
    for sid in sessions:
        identifier(sid)
    return [(sid, dim) for sid in sessions for dim in DIMENSIONS]


def persist(outputs):
    # Refuse a changed rerun before writing anything. Never overwrite study cells.
    for path, raw in outputs.items():
        safe_path(outside_git(path))
        if path.exists() and path.read_bytes() != raw:
            raise ValueError("engine_saved_destination_changed")
    for path, raw in outputs.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(raw)


def description_faults(spec, raw, prompt_predates_item_21):
    """The contract faults a saved Description answer cannot hold (L523).

    A saved answer without a contract field is refused unless the run says its
    prompt predates the field; then the fault is reported as not_assessed. With the
    flag, a rubric without the contract is refused earlier by load_rubric."""
    contract = spec.specification.get("derivation", {}).get("description_contract")
    if contract is None:
        return []
    for row in contract["faults"]:
        present = isinstance(raw, dict) and row["source"] in raw
        if not present and not prompt_predates_item_21:
            raise ValueError(f"engine_saved_missing_field_{row['source']}")
        if present and prompt_predates_item_21:
            raise ValueError(f"engine_saved_field_present_{row['source']}")
    return [row["id"] for row in contract["faults"]] if prompt_predates_item_21 else []


def score_run(runs_root, source_run, destination, rubric, *, prompt_predates_item_21=False):
    spec = rubric if hasattr(rubric, "specification") else load_rubric(rubric)
    # The engine before the Description contract scores these answers (L523).
    older = load_rubric(rubric, description_contract=False) if prompt_predates_item_21 else spec
    identifier(source_run)
    root, destination = Path(runs_root), safe_path(outside_git(destination))
    config, config_sha = read(root / source_run / "config.json")
    source_revision = (spec.base or spec).specification["revision"]
    if config.get("scorer") != source_revision or config.get("steps_version") != 6:
        raise ValueError("engine_saved_source_version")
    cells = inventory(config)
    facts_root = Path(config["inputs_root"]) if "inputs_root" in config else root
    facts_by_task = run_facts(facts_root, dict(facts_sha256=config["sha256"]))
    for facts in facts_by_task.values():
        validate_derivation_facts(spec, facts)
    outputs = {}
    counts = dict.fromkeys(DIMENSIONS, 0)
    for sid, dim in cells:
        source, source_sha = read(root / source_run / "derived" / sid / f"{dim}.r1.json")
        expected = (spec.specification["revision"] if dim == "discernment"
                    and config.get("kept_revision") == "draft_13" else source_revision)
        if source.get("scorer") != expected or source.get("steps_version") != 6:
            raise ValueError("engine_saved_source_cell_version")
        context = config["ai_failure_context"][sid]
        if context["packet_ids"] != config["packet_ids"][sid]:
            raise ValueError("engine_saved_context_mismatch")
        facts = facts_by_task[config["tasks"][sid]]
        missing = (
            description_faults(spec, source["raw_answer"], prompt_predates_item_21)
            if dim == "description"
            else []
        )
        answer, errors = validate_evidence(older, dim, source["raw_answer"], facts, context)
        if errors:
            raise ValueError("engine_saved_validation_refused")
        cell = derive_score(older, dim, answer, facts, context)
        for name in missing:
            cell["faults"][name] = cell["item_statuses"][name] = NOT_ASSESSED
            cell["gates"][name] = dict(status=NOT_ASSESSED, acts=[])
        value = projection(cell, dim, spec)
        value.update(
            source_run=source_run,
            source_cell_sha256=source_sha,
            scorer=spec.specification["revision"],
        )
        outputs[destination / "derived" / sid / f"{dim}.r1.json"] = encoded(value)
        counts[dim] += 1
    receipt = dict(
        format="engine_saved_v2",
        scorer=spec.specification["revision"],
        steps_version=6,
        sessions=config["sessions"],
        dimensions=config["dimensions"],
        source_run=source_run,
        source_config_sha256=config_sha,
        rubric_sha256=spec.sha256,
        tiers_sha256=spec.specification["calibration"]["final_tiers"]["sha256"],
    )
    if prompt_predates_item_21:
        receipt["prompt_predates_item_21"] = True
    outputs[destination / "config.json"] = encoded(receipt)
    persist(outputs)
    return dict(cells=len(cells), dimensions=counts)


def differences(left, right, path=()):
    if isinstance(left, dict) and isinstance(right, dict):
        for key in sorted(left.keys() | right.keys()):
            if key not in left or key not in right:
                yield [*path, key]
            else:
                yield from differences(left[key], right[key], (*path, key))
    elif isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        for index, (a, b) in enumerate(zip(left, right, strict=True)):
            yield from differences(a, b, (*path, index))
    elif type(left) is not type(right) or left != right:
        yield list(path)


def refusal(exc):
    return dict(refusal=safe_refusal_code(exc, type(exc).__name__))
