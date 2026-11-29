"""Build score-version chunks from a scored run folder.

Input: an engine_score_saved destination (config.json, format engine_saved_v2, and
derived/<session>/<dimension>.r1.json cells) and the runs root of the run it scored. The
receipt names that run (<runs root>/<source_run>/config.json) and pins its config bytes.
The run config gives each session's task and packet.md pin, the judge route, the effort,
the facts sheet pins and the prompt receipts (score_versions_pins prompt check). The
engine_sha pin is an argument: the engine commit that produced the levels.
- cohort_rotation (the lab Study 1 runs): each session's order is the build manifest's
  packet_dimension_order (study1_rescore_build), and the manifest's packet.md pin must
  equal the run config's pin, so the order is the one in the packet the judge read.
- hash (sessions scored locally): each session's order is session_dimension_order (L494).
  The run config records it: order_rule "hash" and dimension_orders {session: order}. A
  lab run config records neither key: a hash build of a lab run is refused, and a cohort
  build of a config with either key is refused.
Kept dimensions: the run config's source names the run whose answers they kept; its
config, pinned by source.config_sha256, must record the shipped steps_v6 prompt bytes.
A local driver run folder must hold the run config fields that this module reads.
Each saved cell's source_cell_sha256 must equal the sha256 of the run's derived cell, so a
run that a later resume changed or left incomplete is refused.
Every check runs before the first write. Output is written to a temporary sibling and
published only after every write succeeds; a failure leaves nothing behind.
"""

import os
import shutil
import tempfile
from pathlib import Path

from aiw_scoring.engine_saved import read
from aiw_scoring.engine_score import ORDER_SEED, session_dimension_order
from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS, RubricError
from aiw_scoring.saved_inputs import identifier, safe_path
from aiw_scoring.score_versions_chunks import (
    FORMAT,
    MAX_CHUNK_BYTES,
    SHA256,
    ScoreVersionRefusal,
    bundles,
    canonical_json,
    is_session_id,
    item_names,
    session_entry,
)
from aiw_scoring.score_versions_pins import VERSION_LABELS, PackageDraft13, facts_sha256
from aiw_scoring.step_prompts_v6 import BASELINE
from aiw_scoring.step_scorer_io import outside_git

COHORT_RULE = "reference_set.dimension_orders"


def _read(path):
    """(JSON object, sha256 of the bytes) of a file; safe_path refusals pass through."""
    try:
        value, sha = read(path)
    except OSError:
        raise ScoreVersionRefusal("score_versions_file_missing") from None
    except RubricError:
        raise ScoreVersionRefusal("score_versions_file_invalid") from None
    if not isinstance(value, dict):
        raise ScoreVersionRefusal("score_versions_file_invalid")
    return value, sha


def run_cell(path, expected):
    """Refuse unless the run's derived cell exists and its bytes have the saved sha256.

    A resume deletes a pending session's cells before it scores the session again.
    """
    try:
        raw = safe_path(path).read_bytes()
    except OSError:
        raise ScoreVersionRefusal("score_versions_run_cell_mismatch") from None
    if digest(raw) != expected:
        raise ScoreVersionRefusal("score_versions_run_cell_mismatch")


def _sha(value):
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def saved_receipt(saved_dir, package: PackageDraft13):
    """The engine_score_saved receipt: a draft 13 scoring of 4 dimensions with the package
    rubric and tiers, and no Description answer that predates item 21 (L523)."""
    receipt, _ = _read(Path(saved_dir) / "config.json")
    if receipt.get("scorer") in VERSION_LABELS and receipt["scorer"] != package.revision:
        raise ScoreVersionRefusal("score_versions_version_label_mismatch")
    if (
        receipt.get("format") != "engine_saved_v2"
        or receipt.get("scorer") != package.revision
        or receipt.get("steps_version") != 6
        or "prompt_predates_item_21" in receipt
    ):
        raise ScoreVersionRefusal("score_versions_saved_receipt_invalid")
    dims = receipt.get("dimensions")
    if not isinstance(dims, list) or len(dims) != len(DIMENSIONS) or set(dims) != set(DIMENSIONS):
        raise ScoreVersionRefusal("score_versions_dimensions_invalid")
    if receipt.get("rubric_sha256") != package.pins["rubric_sha256"]:
        raise ScoreVersionRefusal("score_versions_rubric_sha256_mismatch")
    if receipt.get("tiers_sha256") != package.pins["tier_source_sha256"]:
        raise ScoreVersionRefusal("score_versions_tier_source_sha256_mismatch")
    sessions = receipt.get("sessions")
    if not isinstance(sessions, list) or not sessions:
        raise ScoreVersionRefusal("score_versions_no_sessions")
    # Session ids name folders below; check them before the first path is built.
    if not all(is_session_id(sid) for sid in sessions):
        raise ScoreVersionRefusal("score_versions_session_id_invalid")
    if len(set(sessions)) != len(sessions):
        raise ScoreVersionRefusal("score_versions_session_repeated")
    try:
        identifier(receipt.get("source_run"))
    except ValueError:
        raise ScoreVersionRefusal("score_versions_saved_receipt_invalid") from None
    return receipt


def run_config(runs_root, receipt, package: PackageDraft13, *, dry_run=False):
    """The scored run's config, pinned by the receipt, after the route and pin checks."""
    config, sha = _read(Path(runs_root) / receipt["source_run"] / "config.json")
    if sha != receipt.get("source_config_sha256"):
        raise ScoreVersionRefusal("score_versions_run_config_changed")
    # A dry-run folder holds stub answers, not judge answers.
    if config.get("dry_run") is not dry_run:
        raise ScoreVersionRefusal("score_versions_run_not_real")
    if config.get("sessions") != receipt["sessions"]:
        raise ScoreVersionRefusal("score_versions_run_sessions_mismatch")
    rubric = config.get("rubric")
    if (
        not isinstance(rubric, dict)
        or rubric.get("revision") != package.revision
        or rubric.get("sha256") != package.pins["rubric_sha256"]
    ):
        raise ScoreVersionRefusal("score_versions_run_rubric_mismatch")
    pins = config.get("sha256")
    facts = pins.get("facts") if isinstance(pins, dict) else None
    if not isinstance(facts, dict) or not all(_sha(value) for value in facts.values()):
        raise ScoreVersionRefusal("score_versions_facts_sha256_mismatch")
    expected = package.pins["facts_sha256"]
    if facts_sha256({f"task{task}": sha for task, sha in facts.items()}) != expected:
        raise ScoreVersionRefusal("score_versions_facts_sha256_mismatch")
    for name in ("model", "reasoning_effort"):
        if not isinstance(config.get(name), str) or not config[name]:
            raise ScoreVersionRefusal(f"score_versions_run_{name}_invalid")
    return config


def session_facts(config, sid):
    """The task and the packet.md pin of one session in the run config."""
    try:
        task, packet = config["tasks"][sid], config["sha256"]["packets"][sid]["packet.md"]
    except KeyError, TypeError:
        raise ScoreVersionRefusal("score_versions_run_session_missing") from None
    if type(task) is not int or task not in (1, 2):
        raise ScoreVersionRefusal("score_versions_task_invalid")
    return task, packet


def kept_source(runs_root, config, kept):
    """Check the run whose answers the kept dimensions kept: its config, pinned by the run
    config, records the shipped steps_v6 template and kept dimension prompt bytes."""
    if config.get("kept_revision") == "draft_13":
        from aiw_scoring.score_versions_refresh import check_sources

        return check_sources(config)
    source = config.get("source")
    run = source.get("run") if isinstance(source, dict) else None
    try:
        identifier(run)
    except ValueError:
        raise ScoreVersionRefusal("score_versions_kept_source_invalid") from None
    path = Path(runs_root) / run / "config.json"
    if not path.is_file():
        raise ScoreVersionRefusal("score_versions_kept_source_missing")
    value, sha = _read(path)
    if sha != source.get("config_sha256"):
        raise ScoreVersionRefusal("score_versions_kept_source_changed")
    if value.get("scorer") != config.get("scorer") or value.get("steps_version") != 6:
        raise ScoreVersionRefusal("score_versions_kept_source_invalid")
    pins = value.get("sha256")
    recorded = pins.get("prompts") if isinstance(pins, dict) else None
    if not isinstance(recorded, dict):
        raise ScoreVersionRefusal("score_versions_kept_prompt_mismatch_template")
    # The template and the prompt and schema files of each kept dimension, as the source run
    # recorded them.
    parts = {"template": ["template.txt"]}
    parts.update({dim: [f"{dim}.txt", f"{dim}.schema.json"] for dim in kept})
    for part, names in parts.items():
        if any(recorded.get(name) != digest((BASELINE / name).read_bytes()) for name in names):
            raise ScoreVersionRefusal(f"score_versions_kept_prompt_mismatch_{part}")


def hash_orders(config, sessions):
    """session_dimension_order of each session, as the run config records it."""
    recorded = config.get("dimension_orders")
    if config.get("order_rule") != "hash" or not isinstance(recorded, dict):
        raise ScoreVersionRefusal("score_versions_run_order_rule_mismatch")
    orders = {sid: list(session_dimension_order(sid)) for sid in sessions}
    if any(recorded.get(sid) != order for sid, order in orders.items()):
        raise ScoreVersionRefusal("score_versions_run_order_mismatch")
    return orders


def cohort_orders(manifest_path, sessions, packets):
    """Each session's packet order from the build manifest; the manifest's packet.md pin
    must equal the run config pin."""
    manifest, _ = _read(manifest_path)
    assignment = manifest.get("packet_dimension_order")
    inputs = manifest.get("input_sha256")
    if (
        not isinstance(assignment, dict)
        or assignment.get("rule") != COHORT_RULE
        or assignment.get("seed") != ORDER_SEED
        or not isinstance(assignment.get("orders"), dict)
        or not isinstance(inputs, dict)
    ):
        raise ScoreVersionRefusal("score_versions_manifest_invalid")
    orders = {}
    for sid in sessions:
        order = assignment["orders"].get(sid)
        if not isinstance(order, list):
            raise ScoreVersionRefusal("score_versions_manifest_order_missing")
        if inputs.get(f"packets/{sid}/packet.md") != packets[sid]:
            raise ScoreVersionRefusal("score_versions_manifest_packet_mismatch")
        orders[sid] = order
    return orders


def build(saved_dir, runs_root, *, order_rule, manifest, engine_sha, family_ids,
          package: PackageDraft13, max_bytes=MAX_CHUNK_BYTES,
          version_label="recovery_day_v1", dry_run=False):  # fmt: skip
    """Check the saved run and return the bundles; nothing is written.

    ``manifest`` is the build manifest path for cohort_rotation and None for hash.
    ``engine_sha`` is the engine commit that produced the levels (7-32 lowercase hex).
    lab_run_id is the scored run's name (the receipt source_run).
    """
    if (order_rule == "cohort_rotation") == (manifest is None) or order_rule not in (
        "cohort_rotation",
        "hash",
    ):
        raise ScoreVersionRefusal("score_versions_order_rule_invalid")
    if VERSION_LABELS[package.revision] != version_label:
        raise ScoreVersionRefusal("score_versions_version_label_mismatch")
    receipt = saved_receipt(saved_dir, package)
    config = run_config(runs_root, receipt, package, dry_run=dry_run)
    sessions = receipt["sessions"]
    facts = {sid: session_facts(config, sid) for sid in sessions}
    package.check_prompts(config, {task for task, _ in facts.values()})
    kept = [dim for dim in DIMENSIONS if dim not in config["rerun_dimensions"]]
    if kept:
        kept_source(runs_root, config, kept)
    if order_rule == "hash":
        orders = hash_orders(config, sessions)
    elif "order_rule" in config or "dimension_orders" in config:
        raise ScoreVersionRefusal("score_versions_run_order_rule_mismatch")
    else:
        orders = cohort_orders(manifest, sessions, {sid: facts[sid][1] for sid in sessions})
    names = item_names(package.rubric)
    run = Path(runs_root) / receipt["source_run"] / "derived"
    entries = []
    for sid in sessions:
        cells = {}
        for dim in DIMENSIONS:
            cell, _ = _read(Path(saved_dir) / "derived" / sid / f"{dim}.r1.json")
            if (
                cell.get("scorer") != package.revision
                or cell.get("source_run") != receipt["source_run"]
            ):
                raise ScoreVersionRefusal("score_versions_cell_receipt_invalid")
            run_cell(run / sid / f"{dim}.r1.json", cell.get("source_cell_sha256"))
            cells[dim] = cell
        task, packet = facts[sid]
        entries.append(
            session_entry(
                sid,
                task,
                order_rule=order_rule,
                dimension_order=orders[sid],
                packet_sha256=packet,
                cells=cells,
                names=names,
            )
        )
    pins = dict(
        package.pins,
        engine_sha=engine_sha,
        model_route=config["model"],
        reasoning_effort=config["reasoning_effort"],
    )
    return bundles(
        lab_run_id=receipt["source_run"],
        pins=pins,
        expected_pins=package.pins,
        family_ids=family_ids,
        entries=entries,
        max_bytes=max_bytes,
        version_label=version_label,
        dry_run=dry_run,
    )


def _output(path):
    try:
        return safe_path(outside_git(Path(path)))
    except ValueError:
        raise ScoreVersionRefusal("score_versions_output_in_git") from None


def write_chunks(out_dir, chunks):
    """Write chunk-001.json, ... into a new folder outside every git checkout; return
    (name, sessions, bytes, sha256) per chunk. The folder name is claimed first; the files
    go to a temporary sibling that one rename then puts in its place."""
    out = _output(out_dir)
    try:
        out.mkdir()
    except FileExistsError:
        raise ScoreVersionRefusal("score_versions_output_exists") from None
    staging = None
    try:
        staging = Path(tempfile.mkdtemp(prefix=f".{out.name}.", dir=out.parent))
        written = []
        for number, bundle in enumerate(chunks, 1):
            raw = canonical_json(bundle) + b"\n"
            name = f"chunk-{number:03d}.json"
            with (staging / name).open("xb") as stream:
                stream.write(raw)
            written.append((name, len(bundle["sessions"]), len(raw), digest(raw)))
        # POSIX rename replaces the empty claimed folder in one step.
        os.rename(staging, out)
    except BaseException:
        try:
            if staging is not None:
                shutil.rmtree(staging)
        finally:
            out.rmdir()
        raise
    return written


def write_file(path, raw):
    """Write raw to a new file outside every git checkout: a temporary sibling, then a hard
    link that fails if the name exists. Nothing is left behind on failure."""
    out = _output(path)
    handle, staging = tempfile.mkstemp(prefix=f".{out.name}.", dir=out.parent)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(raw)
        try:
            os.link(staging, out)
        except FileExistsError:
            raise ScoreVersionRefusal("score_versions_output_exists") from None
    finally:
        os.unlink(staging)


def bundle_sessions(paths):
    """The session ids of earlier chunk files (the already-imported set)."""
    sessions = []
    for path in paths:
        bundle, _ = _read(path)
        rows = bundle.get("sessions")
        if bundle.get("format") != FORMAT or not isinstance(rows, list):
            raise ScoreVersionRefusal("score_versions_imported_invalid")
        for entry in rows:
            sid = entry.get("session_id") if isinstance(entry, dict) else None
            if not is_session_id(sid):
                raise ScoreVersionRefusal("score_versions_imported_invalid")
            sessions.append(sid)
    return sessions
