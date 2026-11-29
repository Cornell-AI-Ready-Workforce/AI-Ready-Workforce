"""Synthetic L433 calibration and frozen-artifact contracts."""

import hashlib
import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from aiw_scoring.draft11_tiers import (
    FILENAME,
    freeze_provenance,
    freeze_tiers,
    load_frozen_tiers,
    load_provenance,
    provenance_path,
    remap_cells,
    require_final_tiers,
    scored_item_ids,
)
from aiw_scoring.rubric import DEFAULT_RUBRIC
from aiw_scoring.step_prompts_v6 import BASELINE

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))


def test_shipped_provenance_authenticates_without_measured_results():
    rubric = json.loads(DEFAULT_RUBRIC.read_bytes())
    pin = rubric["calibration"]["final_tiers"]
    package = DEFAULT_RUBRIC.parents[2]
    tiers = package / pin["file"].removeprefix("src/aiw_research/")
    provenance = load_provenance(tiers)
    assert provenance.keys() == {"stage", "tier_sha256", "stage_a_sha256", "goal_rule", "runs"}
    assert provenance["goal_rule"].keys() == {"item", "removed", "threshold"}


def test_shipped_final_tiers_load_from_trimmed_provenance():
    path = BASELINE / FILENAME
    assert require_final_tiers(path) == json.loads(path.read_bytes())


def packet(*entries):
    return "## Trace\n\n" + "\n\n".join(f"**{act}** · 00:00 · {label}" for act, label in entries)


def cell(values):
    return dict(
        item_statuses={i: value[0] for i, value in values.items()},
        items=[dict(id=i, status=value[0], acts=value[1]) for i, value in values.items()],
    )


def source(values):
    return {
        ("s", "description"): cell(values),
        ("s", "discernment"): cell({"dis_3": ("no", [])}),
    }


def test_remap_uses_each_packets_first_output_and_preserves_inputs(tmp_path):
    early = packet(("M1", "Person message"), ("R1", "AI revision"), ("M2", "Person message"))
    late = packet(("M1", "Person message"), ("M2", "Person message"), ("R1", "AI revision"))
    paths = [tmp_path / name for name in ("early.trace", "late.trace")]
    for path, text in zip(paths, (early, late), strict=True):
        path.write_text(text)
    cells = {"r": source({"des_3": ("yes", ["M2"]), "des_6": ("yes", ["M2"])})}
    cells["r"].update({("t", d): deepcopy(c) for (_, d), c in list(cells["r"].items())})
    before = deepcopy(cells)
    mapped = remap_cells(cells, dict(zip(("s", "t"), (p.read_text() for p in paths), strict=True)))
    assert cells == before
    assert mapped["r"]["s", "description"]["item_statuses"]["des_3"] == "no"
    assert mapped["r"]["t", "description"]["item_statuses"]["des_3"] == "yes"
    assert mapped["r"]["s", "discernment"]["item_statuses"] == {"dis_3": "yes", "dis_12": "yes"}
    assert mapped["r"]["t", "discernment"]["item_statuses"] == {"dis_3": "no", "dis_12": "no"}


@pytest.mark.parametrize(
    "left,right,expected",
    [("M1", "M2", "yes"), ("M2", "M1", "yes"), ("M2", "M2", "no"), (None, "M2", "cannot_assess")],
)
def test_condition_merge_uses_before_output_acts(left, right, expected):
    values = {
        "des_4": ("yes" if left else "cannot_assess", [left] if left else []),
        "des_16": ("yes", [right]),
    }
    mapped = remap_cells(
        {"r": source(values)},
        {"s": packet(("M1", "Person message"), ("R1", "AI revision"), ("M2", "Person message"))},
    )["r"]
    assert mapped["s", "description"]["item_statuses"] == {"des_16": expected}
    assert mapped["s", "discernment"]["item_statuses"]["dis_12"] == "yes"


@pytest.mark.parametrize("target", ["File A and File B", ""])
@pytest.mark.parametrize(
    "position,before_status,after_status", [(0, "yes", "no"), (1, "yes", "yes"), (2, "no", "yes")]
)
def test_remap_uses_independent_timing_for_shape_and_content(
    target, position, before_status, after_status
):
    entries = [
        ("R1", "AI revision · File A · version 1 · `a`"),
        ("R2", "AI revision · File B · version 1 · `b`"),
    ]
    entries.insert(
        position,
        ("M1", f"Person message (open document: File B)\n```text\nRevise {target}.\n```"),
    )
    cells = source({item: ("yes", ["M1"]) for item in ("des_3", "des_5", "des_6")})
    mapped = remap_cells({"r": cells}, {"s": packet(*entries)})["r"]
    assert "des_5" not in mapped["s", "description"]["item_statuses"]
    assert mapped["s", "description"]["item_statuses"] == {
        "des_3": before_status,
        "des_6": before_status,
        "des_16": "no",
    }
    assert mapped["s", "discernment"]["item_statuses"] == {
        "dis_3": after_status,
        "dis_12": after_status,
    }


def test_remap_unsubmitted_slot_uses_real_file_outputs_for_unresolved_labels():
    text = (
        "## Brief\nDeliverables: Flyer; Registration form.\n\n"
        "## Starting deliverables\n\n"
        "**R1** · Spring flyer · starting template · `a`\n\n"
        "**R2** · Sign-up form · starting template · `b`\n\n"
        + packet(
            ("R3", "AI revision · Spring flyer · version 1 · `a`"),
            ("R4", "AI revision · Sign-up form · version 1 · `b`"),
            ("M1", "Person message\n```text\nAdd the date.\n```"),
            ("M2", "Person message\n```text\nUpdate the Registration form.\n```"),
        )
        + "\n\n## Final deliverables\n\n"
        "### Flyer: Spring flyer, final revision R3 `a`\n\n"
        "### Registration form\nNot submitted.\n"
    )
    cells = source({"des_3": ("yes", ["M1"]), "des_6": ("yes", ["M2"])})
    cells["s", "discernment"] = cell({"dis_3": ("yes", ["M2"])})
    mapped = remap_cells({"r": cells}, {"s": text})["r"]
    assert mapped["s", "description"]["item_statuses"]["des_3"] == "no"
    assert mapped["s", "description"]["item_statuses"]["des_6"] == "no"
    assert mapped["s", "discernment"]["item_statuses"] == {"dis_3": "yes", "dis_12": "yes"}


def test_unknown_act_stops_freeze_instead_of_inventing_a_timing():
    with pytest.raises(ValueError, match="unknown_act"):
        remap_cells({"r": source({"des_3": ("yes", ["M404"])})}, {"s": "## Trace\n"})


@pytest.mark.parametrize(
    "target,expected",
    [("File A", "yes"), ("File B", "no"), ("File A and File B", "yes"), ("", "yes")],
)
def test_dis3_calibration_drops_only_before_target_file_output(target, expected):
    text = packet(
        ("R1", "AI revision · File A · version 1 · `a`"),
        ("M1", f"Person message\n\n```text\nShorten {target}\n```"),
        ("R2", "AI revision · File B · version 1 · `b`"),
    )
    cells = source({})
    cells["s", "discernment"] = cell({"dis_3": ("yes", ["M1"])})
    mapped = remap_cells({"r": cells}, {"s": text})
    assert mapped["r"]["s", "discernment"]["item_statuses"]["dis_3"] == expected


def test_frozen_tiers_authenticate_bytes_and_refuse_overwrite(tmp_path):
    path = tmp_path / "tiers.json"
    rows = {"dis_12": dict(tier="hard", guess=False)}
    sha = freeze_tiers(path, rows)
    assert sha == hashlib.sha256(path.read_bytes()).hexdigest()
    assert load_frozen_tiers(path) == rows
    with pytest.raises(ValueError, match="already_frozen"):
        freeze_tiers(path, rows)
    path.write_text(json.dumps({"dis_12": dict(tier="easy", guess=False)}))
    with pytest.raises(ValueError, match="hash_mismatch"):
        load_frozen_tiers(path)


@pytest.mark.parametrize(
    "case,error",
    [
        ("valid", None),
        ("stage_a", "draft11_final_tiers_required"),
        ("removed_goal", None),
        ("missing_dil_8", "draft11_final_inventory_mismatch"),
        ("provenance_sidecar", "draft11_provenance_hash_mismatch"),
        ("tiers_after_provenance", "draft11_provenance_tiers_mismatch"),
        ("receipt_filename", "draft11_tiers_receipt_invalid"),
        ("receipt_tokens", "draft11_tiers_receipt_invalid"),
    ],
)
def test_require_final_tiers_guards(tmp_path, case, error):
    path = tmp_path / "tiers.json"
    rows = {item: dict(tier="easy", guess=False) for item in scored_item_ids()}
    goal = dict(removed=case == "removed_goal")
    if goal["removed"]:
        rows.pop("des_2")
    elif case == "missing_dil_8":
        rows.pop("dil_8")
    sha = freeze_tiers(path, rows)
    freeze_provenance(
        path,
        dict(stage="A" if case == "stage_a" else "B", tier_sha256=sha, goal_rule=goal),
    )
    receipt = path.with_suffix(".json.sha256")
    if case == "provenance_sidecar":
        target = provenance_path(path)
        target.with_suffix(".json.sha256").write_text(f"{'0' * 64}  {target.name}\n")
    elif case == "tiers_after_provenance":
        rows["dil_8"]["tier"] = "hard"
        path.write_text(json.dumps(rows))
        receipt.write_text(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n")
    elif case == "receipt_filename":
        receipt.write_text(f"{sha}  wrong.json\n")
    elif case == "receipt_tokens":
        receipt.write_text(f"{sha}  {path.name}  extra\n")
    if error is None:
        assert require_final_tiers(path) == rows
    else:
        with pytest.raises(ValueError, match=f"^{error}$"):
            require_final_tiers(path)


@pytest.mark.parametrize(
    "payload",
    [
        '{"dis_12":{"tier":"hard","guess":false},"dis_12":{"tier":"easy","guess":false}}',
        '{"del_4":{"tier":"hard","guess":false}}',
        '{"dis_12":{"tier":"other","guess":false}}',
    ],
)
def test_invalid_frozen_artifacts_fail_with_matching_hash(tmp_path, payload):
    path = tmp_path / "tiers.json"
    path.write_text(payload)
    path.with_suffix(".json.sha256").write_text(
        f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
    )
    with pytest.raises(ValueError, match="draft11_"):
        load_frozen_tiers(path)


def test_frozen_tiers_reject_missing_required_items(tmp_path):
    freeze_tiers(tmp_path / FILENAME, {"dis_12": dict(tier="hard", guess=False)})
    with pytest.raises(ValueError, match="required_tiers_missing"):
        load_frozen_tiers(
            tmp_path / FILENAME, required_items={"dis_12", "dis_10"}, allow_pending=True
        )
