"""The score-version builder on a synthetic scored run."""

import dataclasses
import json
import shutil

import pytest
from rerun_fixture import MODEL, RUN, SESSIONS, SOURCE
from score_versions_fixture import (
    change_cell,
    change_config,
    change_receipt,
    change_source,
    edit,
    lab_shaped,
    manifest,
    scored,
    write_json,
)

from aiw_scoring import score_versions_build
from aiw_scoring.engine_score import session_dimension_order
from aiw_scoring.hashes import digest
from aiw_scoring.rubric import DIMENSIONS
from aiw_scoring.score_versions_build import build, bundle_sessions, write_chunks
from aiw_scoring.score_versions_chunks import ScoreVersionRefusal, canonical_json, chunk_bytes

FAMILIES = ["family-1"]
ENGINE = "0123456789ab"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    with pytest.MonkeyPatch.context() as patch:
        return scored(tmp_path_factory.mktemp("built"), patch)


@pytest.fixture
def run(built, tmp_path):
    """A fresh copy of the module's scored run: tests change files in place."""
    root, saved, package = built
    shutil.copytree(root, tmp_path / "runs")
    shutil.copytree(saved, tmp_path / "saved")
    return tmp_path / "runs", tmp_path / "saved", package


def make(run, order_rule="hash", manifest_path=None, **kwargs):
    root, saved, package = run
    kwargs = dict(engine_sha=ENGINE, family_ids=FAMILIES, package=package) | kwargs
    return build(saved, root, order_rule=order_rule, manifest=manifest_path, **kwargs)


def refused(code, run, **kwargs):
    with pytest.raises(ScoreVersionRefusal) as caught:
        make(run, **kwargs)
    assert str(caught.value) == f"score_versions_{code}"


def test_a_hash_order_run_builds_one_bundle_from_the_saved_cells(run):
    root, saved, package = run
    [bundle] = make(run)
    config = json.loads((root / RUN / "config.json").read_bytes())
    assert bundle["lab_run_id"] == RUN and bundle["family_ids"] == FAMILIES
    assert bundle["pins"] == dict(
        package.pins, engine_sha=ENGINE, model_route=MODEL, reasoning_effort="high"
    )
    assert [entry["session_id"] for entry in bundle["sessions"]] == SESSIONS
    for entry in bundle["sessions"]:
        sid = entry["session_id"]
        assert entry["task"] == config["tasks"][sid]
        assert entry["order_rule"] == "hash"
        assert entry["dimension_order"] == list(session_dimension_order(sid))
        assert entry["packet_sha256"] == config["sha256"]["packets"][sid]["packet.md"]
        for dim in DIMENSIONS:
            cell = json.loads((saved / "derived" / sid / f"{dim}.r1.json").read_bytes())
            record = entry["dimensions"][dim]
            assert {name: cell[name] for name in record} == record
    text = json.dumps(bundle)
    assert "zebra-quartz" not in text and "joined_answer_sha256" not in text


def test_a_cohort_run_takes_the_manifest_order(run, tmp_path):
    root, saved, _ = run
    hashed = make(run)[0]["sessions"]
    change_config(root, saved, lab_shaped)
    path = tmp_path / "manifest.json"
    orders = manifest(root, path)["packet_dimension_order"]["orders"]
    [bundle] = make(run, order_rule="cohort_rotation", manifest_path=path)
    assert {e["session_id"]: e["dimension_order"] for e in bundle["sessions"]} == orders
    assert orders != {e["session_id"]: e["dimension_order"] for e in hashed}
    assert {e["order_rule"] for e in bundle["sessions"]} == {"cohort_rotation"}
    assert [e["entry_sha256"] for e in bundle["sessions"]] != [e["entry_sha256"] for e in hashed]


def test_the_order_rule_must_be_the_one_the_run_config_records(run, tmp_path):
    root, saved, _ = run
    path = tmp_path / "manifest.json"
    manifest(root, path)
    cohort = dict(order_rule="cohort_rotation", manifest_path=path)
    refused("run_order_rule_mismatch", run, **cohort)
    change_config(root, saved, lambda c: c.update(order_rule="cohort_rotation"))
    refused("run_order_rule_mismatch", run)
    refused("run_order_rule_mismatch", run, **cohort)
    change_config(root, saved, lambda c: c.update(order_rule="hash"))
    assert make(run)
    order = list(reversed(session_dimension_order(SESSIONS[1])))
    change_config(root, saved, lambda c: c["dimension_orders"].update({SESSIONS[1]: order}))
    refused("run_order_mismatch", run)
    change_config(root, saved, lambda c: c["dimension_orders"].pop(SESSIONS[1]))
    refused("run_order_mismatch", run)
    change_config(root, saved, lambda c: c.pop("order_rule"))
    refused("run_order_rule_mismatch", run)
    # dimension_orders alone still records an order, so the manifest order may not replace it.
    refused("run_order_rule_mismatch", run, **cohort)
    change_config(root, saved, lambda c: c.update(order_rule="hash"))
    change_config(root, saved, lambda c: c.pop("dimension_orders"))
    refused("run_order_rule_mismatch", run)
    # A lab re-run config records no order: only the manifest order builds it.
    change_config(root, saved, lambda c: c.pop("order_rule"))
    assert make(run, **cohort)


def test_a_manifest_that_is_not_the_scored_packets_is_refused(run, tmp_path):
    root = run[0]
    change_config(root, run[1], lab_shaped)
    path = tmp_path / "manifest.json"
    cohort = dict(order_rule="cohort_rotation", manifest_path=path)
    manifest(root, path, orders={SESSIONS[0]: list(DIMENSIONS)})
    refused("manifest_order_missing", run, **cohort)
    value = manifest(root, path)
    value["input_sha256"][f"packets/{SESSIONS[1]}/packet.md"] = "f" * 64
    write_json(path, value)
    refused("manifest_packet_mismatch", run, **cohort)
    order = manifest(root, path)["packet_dimension_order"]
    manifest(root, path, packet_dimension_order=dict(order, seed=1))
    refused("manifest_invalid", run, **cohort)
    manifest(root, path, packet_dimension_order=dict(order, rule="hash"))
    refused("manifest_invalid", run, **cohort)
    orders = dict(order["orders"], **{SESSIONS[2]: list(DIMENSIONS[:3])})
    manifest(root, path, orders=orders)
    refused("dimension_order_invalid", run, **cohort)
    refused("order_rule_invalid", run, order_rule="cohort_rotation")
    refused("order_rule_invalid", run, manifest_path=path)
    path.write_text("[]")
    refused("file_invalid", run, **cohort)
    refused("file_missing", run, order_rule="cohort_rotation", manifest_path=path.parent / "x")


RECEIPT_CHANGES = [
    (lambda r: r.update(prompt_predates_item_21=True), "saved_receipt_invalid"),
    (lambda r: r.update(scorer="draft_11"), "saved_receipt_invalid"),
    (lambda r: r.update(format="engine_saved_v1"), "saved_receipt_invalid"),
    (lambda r: r.update(steps_version=5), "saved_receipt_invalid"),
    (lambda r: r.update(dimensions=list(DIMENSIONS[:3])), "dimensions_invalid"),
    (lambda r: r.update(dimensions=[*DIMENSIONS, "x"]), "dimensions_invalid"),
    (lambda r: r.update(rubric_sha256="0" * 64), "rubric_sha256_mismatch"),
    (lambda r: r.update(tiers_sha256="0" * 64), "tier_source_sha256_mismatch"),
    (lambda r: r.update(sessions=[]), "no_sessions"),
    (lambda r: r.update(sessions=[*r["sessions"], r["sessions"][0]]), "session_repeated"),
    (lambda r: r.update(sessions=["../x"]), "session_id_invalid"),
    (lambda r: r.update(source_config_sha256="0" * 64), "run_config_changed"),
    (lambda r: r.update(sessions=r["sessions"][:2]), "run_sessions_mismatch"),
]


@pytest.mark.parametrize(("change", "code"), RECEIPT_CHANGES)
def test_a_receipt_outside_the_package_draft13_is_refused(run, change, code):
    change_receipt(run[1], change)
    refused(code, run)


CONFIG_CHANGES = [
    (lambda c: c.update(dry_run=True), "run_not_real"),
    (lambda c: c.pop("dry_run"), "run_not_real"),
    (lambda c: c["rubric"].update(revision="draft_11"), "run_rubric_mismatch"),
    (lambda c: c["rubric"].update(sha256="0" * 64), "run_rubric_mismatch"),
    (
        lambda c: c["rubric"]["template_sha256"].update({"1": "0" * 64}),
        "prompt_mismatch_description",
    ),
    (
        lambda c: c["rubric"]["description_prompt_sha256"].update({"2": "0" * 64}),
        "prompt_mismatch_description",
    ),
    (
        lambda c: c["rubric"]["description_schema_sha256"].pop("2"),
        "prompt_mismatch_description",
    ),
    (lambda c: c["rubric"].update(template_sha256={}), "prompt_mismatch_description"),
    (lambda c: c.update(rerun_dimensions=[]), "run_dimensions_invalid"),
    (lambda c: c.update(rerun_dimensions=["description", "x"]), "run_dimensions_invalid"),
    (lambda c: c.update(rerun_dimensions="description"), "run_dimensions_invalid"),
    (lambda c: c.update(scorer="draft_9"), "run_scorer_unknown"),
    # Every dimension re-run: each needs its own recorded receipts.
    (lambda c: c.update(rerun_dimensions=list(DIMENSIONS)), "prompt_mismatch_delegation"),
    (lambda c: c["sha256"]["facts"].update({"1": "0" * 64}), "facts_sha256_mismatch"),
    (lambda c: c["sha256"]["facts"].pop("2"), "facts_sha256_mismatch"),
    (lambda c: c.update(model=""), "run_model_invalid"),
    (lambda c: c.pop("reasoning_effort"), "run_reasoning_effort_invalid"),
    (lambda c: c["tasks"].pop(SESSIONS[1]), "run_session_missing"),
    (lambda c: c["tasks"].update({SESSIONS[1]: 3}), "task_invalid"),
    (lambda c: c["sha256"]["packets"].pop(SESSIONS[2]), "run_session_missing"),
]


@pytest.mark.parametrize(("change", "code"), CONFIG_CHANGES)
def test_a_run_config_outside_the_package_draft13_is_refused(run, change, code):
    root, saved, _ = run
    change_config(root, saved, change)
    refused(code, run)


@pytest.mark.parametrize("dim", [dim for dim in DIMENSIONS if dim != "description"])
def test_a_kept_dimension_whose_source_prompt_differs_is_refused(run, dim):
    """The kept dimensions' saved answers came from the source revision's prompt."""
    root, saved, package = run
    renders = json.loads(json.dumps(package.renders))
    renders["draft_11"]["task2"][dim]["schema"] = "0" * 64
    changed = dataclasses.replace(package, renders=renders)
    refused(f"prompt_mismatch_{dim}", (root, saved, changed))


@pytest.mark.parametrize("engine_sha", ["012345", "0" * 33, "ABCDEF0", "0123456g", 1234567])
def test_an_engine_sha_outside_7_to_32_lowercase_hex_is_refused(run, engine_sha):
    refused("engine_sha_invalid", run, engine_sha=engine_sha)


def test_the_kept_dimensions_source_records_the_shipped_steps_v6_prompts(run):
    root, saved, _ = run
    # Description was re-run, so its source prompt does not matter.
    change_source(root, saved, lambda c: c["sha256"]["prompts"].update({"description.txt": "0"}))
    assert make(run)
    for name, part in (
        ("delegation.schema.json", "delegation"),
        ("diligence.txt", "diligence"),
        ("template.txt", "template"),
    ):
        recorded = json.loads((root / SOURCE / "config.json").read_bytes())["sha256"]["prompts"]
        for value in ("0", None):
            prompts = {key: sha for key, sha in recorded.items() if key != name}
            prompts.update({} if value is None else {name: value})
            change_source(root, saved, lambda c, p=prompts: c["sha256"].update(prompts=p))
            refused(f"kept_prompt_mismatch_{part}", run)
        change_source(root, saved, lambda c, p=recorded: c["sha256"].update(prompts=p))
        assert make(run)


SOURCE_CHANGES = [
    (lambda c: c.update(scorer="draft_10"), "kept_source_invalid"),
    (lambda c: c.update(steps_version=5), "kept_source_invalid"),
    (lambda c: c["sha256"].pop("prompts"), "kept_prompt_mismatch_template"),
]


@pytest.mark.parametrize(("change", "code"), SOURCE_CHANGES)
def test_a_kept_source_outside_the_draft_11_steps_v6_run_is_refused(run, change, code):
    change_source(run[0], run[1], change)
    refused(code, run)


def test_a_kept_source_that_is_missing_or_changed_is_refused(run):
    root, saved, _ = run
    edit(root / SOURCE / "config.json", lambda c: c.update(note="changed"))
    refused("kept_source_changed", run)
    (root / SOURCE / "config.json").unlink()
    refused("kept_source_missing", run)
    for value in ("../x", None):
        change_config(root, saved, lambda c, v=value: c["source"].update(run=v))
        refused("kept_source_invalid", run)
    change_config(root, saved, lambda c: c.pop("source"))
    refused("kept_source_invalid", run)


def test_a_saved_cell_copies_its_bound_faults_and_cannot_assess_rows_unchanged(run):
    sid, dim = SESSIONS[0], "delegation"
    path = run[1] / "derived" / sid / f"{dim}.r1.json"
    item = sorted(json.loads(path.read_bytes())["item_statuses"])[0]

    def change(cell):
        cell["faults"] = {name: True for name in cell["faults"]}
        cell.update(
            lower_bound=not cell["lower_bound"],
            cannot_assess=[dict(item=item, reason="absent_record", note="x")],
        )

    change_cell(run[1], sid, dim, change)
    cell = json.loads(path.read_bytes())
    assert cell["faults"] and cell["lower_bound"] is True
    record = make(run)[0]["sessions"][0]["dimensions"][dim]
    assert record["lower_bound"] is True and record["faults"] == cell["faults"]
    assert record["cannot_assess"] == [dict(item=item, reason="absent_record")]


CELL_CHANGES = [
    (lambda c: c.update(scorer="draft_11"), "cell_receipt_invalid"),
    (lambda c: c.update(source_run="other-r1"), "cell_receipt_invalid"),
    (lambda c: c.update(source_cell_sha256="0" * 64), "run_cell_mismatch"),
    (lambda c: c.update(level=None), "level_invalid"),
    (lambda c: c["item_statuses"].update({"invented free text": "yes"}), "item_statuses_invalid"),
    (
        lambda c: c.update(cannot_assess=[dict(item="dil_1", reason="note")]),
        "cannot_assess_invalid",
    ),
]


@pytest.mark.parametrize(("change", "code"), CELL_CHANGES)
def test_a_cell_outside_the_record_refuses_the_whole_build(run, change, code):
    change_cell(run[1], SESSIONS[2], "diligence", change)
    refused(code, run)


def test_a_missing_cell_refuses_the_whole_build(run):
    (run[1] / "derived" / SESSIONS[1] / "delegation.r1.json").unlink()
    refused("file_missing", run)


@pytest.mark.parametrize("order_rule", ["hash", "cohort_rotation"])
def test_a_run_cell_changed_or_deleted_after_the_save_refuses_the_whole_build(
    run, tmp_path, order_rule
):
    root, saved, _ = run
    rule = dict(order_rule=order_rule)
    if order_rule == "cohort_rotation":
        change_config(root, saved, lab_shaped)
        rule.update(manifest_path=tmp_path / "manifest.json")
        manifest(root, rule["manifest_path"])
    assert make(run, **rule)
    path = root / RUN / "derived" / SESSIONS[0] / "description.r1.json"
    path.write_bytes(path.read_bytes() + b"\n")
    refused("run_cell_mismatch", run, **rule)
    path.unlink()
    refused("run_cell_mismatch", run, **rule)


def test_a_cannot_assess_row_keeps_its_item_and_reason_only(run):
    row = dict(item="dil_1", reason="ai_turn_failed", ref="R7", note="invented note text")
    change_cell(run[1], SESSIONS[2], "diligence", lambda c: c.update(cannot_assess=[row]))
    [bundle] = make(run)
    record = bundle["sessions"][2]["dimensions"]["diligence"]
    assert record["cannot_assess"] == [dict(item="dil_1", reason="ai_turn_failed")]
    assert "invented note text" not in json.dumps(bundle)


def test_chunks_split_the_sessions_and_are_written_once(run, tmp_path):
    [whole] = make(run)
    parts = make(run, max_bytes=chunk_bytes(whole) - 1)
    assert [len(part["sessions"]) for part in parts] == [2, 1]
    out = tmp_path / "chunks"
    written = write_chunks(out, parts)
    assert [row[:2] for row in written] == [("chunk-001.json", 2), ("chunk-002.json", 1)]
    for (name, _, size, sha), part in zip(written, parts, strict=True):
        raw = (out / name).read_bytes()
        assert raw == canonical_json(part) + b"\n"
        assert (len(raw), digest(raw)) == (size, sha)
    assert sorted(path.name for path in out.iterdir()) == ["chunk-001.json", "chunk-002.json"]
    assert bundle_sessions(sorted(out.iterdir())) == SESSIONS
    with pytest.raises(ScoreVersionRefusal, match="^score_versions_output_exists$"):
        write_chunks(out, parts)


def test_a_later_chunk_failure_leaves_nothing(run, tmp_path, monkeypatch):
    [whole] = make(run)
    parts = make(run, max_bytes=chunk_bytes(whole) - 1)
    parent = tmp_path / "out"
    parent.mkdir()
    calls = []

    def encode(value):
        calls.append(value)
        if len(calls) == 2:
            raise OSError("synthetic disk full")
        return canonical_json(value)

    monkeypatch.setattr(score_versions_build, "canonical_json", encode)
    with pytest.raises(OSError, match="synthetic disk full"):
        write_chunks(parent / "chunks", parts)
    assert len(calls) == 2 and list(parent.iterdir()) == []

    def rename(*args):
        raise OSError("synthetic rename failure")

    monkeypatch.setattr(score_versions_build.os, "rename", rename)
    with pytest.raises(OSError, match="synthetic rename failure"):
        write_chunks(parent / "chunks", parts)
    assert len(calls) == 4 and list(parent.iterdir()) == []


def test_a_failed_staging_folder_or_cleanup_still_frees_the_output(run, tmp_path, monkeypatch):
    chunks = make(run)
    parent = tmp_path / "out"
    parent.mkdir()

    def fail(*args, **kwargs):
        raise OSError("synthetic failure")

    with monkeypatch.context() as patch:
        patch.setattr(score_versions_build.tempfile, "mkdtemp", fail)
        with pytest.raises(OSError, match="synthetic failure"):
            write_chunks(parent / "chunks", chunks)
    assert list(parent.iterdir()) == []
    with monkeypatch.context() as patch:
        patch.setattr(score_versions_build.os, "rename", fail)
        patch.setattr(score_versions_build.shutil, "rmtree", fail)
        with pytest.raises(OSError, match="synthetic failure"):
            write_chunks(parent / "chunks", chunks)
    # The staging folder that rmtree failed to delete stays; the claimed name is free.
    assert [path.name.startswith(".chunks.") for path in parent.iterdir()] == [True]
    assert len(write_chunks(parent / "chunks", chunks)) == 1


def test_chunks_are_never_written_inside_a_git_checkout(run, tmp_path):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    with pytest.raises(ScoreVersionRefusal, match="^score_versions_output_in_git$"):
        write_chunks(tmp_path / "repo" / "chunks", make(run))
    assert not (tmp_path / "repo" / "chunks").exists()


def test_earlier_chunk_files_must_be_score_version_bundles(tmp_path):
    path = tmp_path / "chunk.json"
    for value in ({"format": "other", "sessions": []}, {"format": "aiw-score-versions/1"}):
        write_json(path, value)
        with pytest.raises(ScoreVersionRefusal, match="^score_versions_imported_invalid$"):
            bundle_sessions([path])
    write_json(path, {"format": "aiw-score-versions/1", "sessions": [{"session_id": "x"}]})
    with pytest.raises(ScoreVersionRefusal, match="^score_versions_imported_invalid$"):
        bundle_sessions([path])
