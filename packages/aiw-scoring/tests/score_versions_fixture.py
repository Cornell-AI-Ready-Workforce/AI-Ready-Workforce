"""A synthetic draft 13 scored run for the score-version builder tests.

rerun_fixture writes an invented draft 11 run; the stub judge re-runs Description and
engine_saved scores the result into an engine_saved_v2 folder. Its facts sheets are
invented, so the expected package keeps the shipped pins except facts_sha256, and its
draft 13 and draft 11 renders use the fixture facts. The source run config records the
shipped steps_v6 prompt digests, and the run config records the hash order. No real data.
"""

import json
from pathlib import Path

from rerun_fixture import RUBRIC, RUN, SOURCE, Judge, prepare, real

from aiw_scoring.engine_rerun import plan_rerun
from aiw_scoring.engine_saved import score_run
from aiw_scoring.engine_score import session_dimension_order
from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS, SCHEMAS, load_rubric
from aiw_scoring.score_versions_pins import (
    PackageDraft13,
    facts_sha256,
    package_draft13,
    render_receipts,
)
from aiw_scoring.step_prompts_v6 import BASELINE, study1_facts

DRAFT11 = SCHEMAS / "study1-draft11.json"
PROMPTS = (
    "template.txt",
    *(f"{dim}{ext}" for dim in DIMENSIONS for ext in (".txt", ".schema.json")),
)


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n")


def scored(tmp_path, monkeypatch):
    """(runs root, saved folder, expected package) of a synthetic draft 13 run."""
    root, cases = prepare(tmp_path, monkeypatch)
    # A prepared steps_v6 source run records its prompt file digests (the removed
    # step_scorer_prepare.prepare).
    digests = {name: digest((BASELINE / name).read_bytes()) for name in PROMPTS}
    edit(root / SOURCE / "config.json", lambda c: c["sha256"].update(prompts=digests))
    real(plan_rerun(root, SOURCE, RUBRIC), Judge(cases), max_workers=1)
    edit(root / RUN / "config.json", record_hash_order)
    saved = tmp_path / "saved"
    score_run(root, RUN, saved, RUBRIC)
    return root, saved, package(root)


def package(root):
    config = json.loads((root / RUN / "config.json").read_bytes())
    sheets = config["sha256"]["facts"]
    facts = {
        int(task): study1_facts(
            json.loads((root / "facts" / f"facts-sheet-v1-task{task}.json").read_bytes())
        )
        for task in sheets
    }
    rubric = load_rubric(RUBRIC)
    renders = dict(
        draft_13=render_receipts(rubric, facts),
        draft_11=render_receipts(load_rubric(DRAFT11), facts),
    )
    pins = dict(
        package_draft13().pins,
        facts_sha256=facts_sha256({f"task{task}": sha for task, sha in sheets.items()}),
    )
    return PackageDraft13(rubric, pins, renders)


def edit(path, change):
    value = json.loads(path.read_text())
    change(value)
    write_json(path, value)
    return digest(path.read_bytes())


def record_hash_order(config):
    """The local driver contract: the run config records the hash order it used."""
    orders = {sid: list(session_dimension_order(sid)) for sid in config["sessions"]}
    config.update(order_rule="hash", dimension_orders=orders)


def lab_shaped(config):
    """A lab re-run config: no recorded order."""
    del config["order_rule"], config["dimension_orders"]


def change_config(root, saved, change):
    """Change the run config and re-pin it in the saved receipt."""
    sha = edit(root / RUN / "config.json", change)
    change_receipt(saved, lambda receipt: receipt.update(source_config_sha256=sha))


def change_source(root, saved, change):
    """Change the kept dimensions' source run config and re-pin it in the run config."""
    sha = edit(root / SOURCE / "config.json", change)
    change_config(root, saved, lambda config: config["source"].update(config_sha256=sha))


def change_receipt(saved, change):
    edit(saved / "config.json", change)


def change_cell(saved, sid, dim, change):
    edit(saved / "derived" / sid / f"{dim}.r1.json", change)


def manifest(root, path, orders=None, **changes):
    """A build manifest with the cohort orders and the run config's packet.md pins."""
    config = json.loads((root / RUN / "config.json").read_bytes())
    sessions = config["sessions"]
    rotation = [list(DIMENSIONS[n:] + DIMENSIONS[:n]) for n in range(len(DIMENSIONS))]
    value = dict(
        packet_dimension_order=dict(
            rule="reference_set.dimension_orders",
            seed=20261025,
            ref_id="t1_session_id",
            orders=orders
            if orders is not None
            else {sid: rotation[n % 4] for n, sid in enumerate(sessions)},
        ),
        input_sha256={
            f"packets/{sid}/packet.md": config["sha256"]["packets"][sid]["packet.md"]
            for sid in sessions
        },
    )
    value.update(changes)
    write_json(Path(path), value)
    return value
