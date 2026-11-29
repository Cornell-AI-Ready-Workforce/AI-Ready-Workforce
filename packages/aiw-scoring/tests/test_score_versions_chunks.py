"""Score-version entries, pins and chunks. Synthetic values only."""

import json
from uuid import UUID

import pytest

from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.hashes import digest
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import DIMENSIONS, SCHEMAS, _package_root, _read, load_rubric, read_json
from aiw_scoring.rubric_schemas import wire_schema
from aiw_scoring.scenario_binding import load_package_binding
from aiw_scoring.score_versions_chunks import (
    FORMAT,
    PIN_SHAS,
    VERSION_LABEL,
    ScoreVersionRefusal,
    bundles,
    canonical_json,
    check_pins,
    chunk_bytes,
    dimension_record,
    item_names,
    session_entry,
    step_tiers,
)
from aiw_scoring.score_versions_pins import RUBRIC_REVISION, facts_sha256, package_draft13
from aiw_scoring.version_pins import BINDING, SHEETS, entry_sha256, version_pins

RUBRIC = load_rubric(SCHEMAS / "study1-draft13.json")
NAMES = item_names(RUBRIC)
ITEM = dict(description="des_1", delegation="del_5", discernment="dis_8", diligence="dil_1")
GATE = dict(description="des_15", delegation="del_12", discernment="dis_1", diligence="dil_5")
PINS = {name: f"{n:x}" * 64 for n, name in enumerate(PIN_SHAS, 1)}
RUN_PINS = dict(PINS, engine_sha="0123456789ab", model_route="judge-route", reasoning_effort="high")


def cell(dim="description", **changes):
    value = dict(
        level=3,
        lower_bound=False,
        yes=4,
        medium_or_hard=2,
        hard=1,
        item_statuses={ITEM[dim]: "yes", GATE[dim]: "no"},
        faults={GATE[dim]: False},
        cannot_assess=[dict(item=ITEM[dim], reason="absent_record", ref="R1", note="free text")],
        score=12,
        reasons=["invented reason"],
    )
    return value | changes


def entry(number=1, **changes):
    kwargs = dict(
        order_rule="hash",
        dimension_order=list(reversed(DIMENSIONS)),
        packet_sha256="a" * 64,
        cells={dim: cell(dim) for dim in DIMENSIONS},
        names=NAMES,
    )
    sid = changes.pop("session_id", str(UUID(int=number)))
    task = changes.pop("task", 1)
    return session_entry(sid, task, **kwargs | changes)


def refused(code, call, *args, **kwargs):
    with pytest.raises(ScoreVersionRefusal) as caught:
        call(*args, **kwargs)
    assert str(caught.value) == f"score_versions_{code}"


def test_step_tiers_lists_each_item_and_graded_step_in_rubric_order_without_gates():
    tiers = step_tiers(RUBRIC)
    assert list(tiers)[:3] == ["des_1", "des_2", "des_3"]
    assert {"dis_8", "dis_9", "dis_10"} <= set(tiers) and "dis_8_10" not in tiers
    assert not set(tiers) & {"des_15", "des_21", "del_12", "dil_5", "dil_10"}
    assert set(tiers) == set(RUBRIC.tiers)
    assert all(tiers[step] == (dim, RUBRIC.tiers[step]["tier"]) for step, (dim, _) in tiers.items())
    assert all(step in NAMES[dim] for step, (dim, _) in tiers.items())


def test_a_session_entry_keeps_only_the_record_fields():
    value = entry()
    assert set(value) == {
        "session_id",
        "task",
        "order_rule",
        "dimension_order",
        "packet_sha256",
        "entry_sha256",
        "dimensions",
    }
    assert value["entry_sha256"] == entry_sha256(value)
    assert list(value["dimensions"]) == list(DIMENSIONS)
    record = value["dimensions"]["description"]
    assert set(record) == {
        "level",
        "lower_bound",
        "yes",
        "medium_or_hard",
        "hard",
        "item_statuses",
        "faults",
        "cannot_assess",
    }
    assert record["cannot_assess"] == [dict(item="des_1", reason="absent_record")]
    assert "free text" not in json.dumps(value) and "invented" not in json.dumps(value)


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        (dict(level=0), "level_invalid"),
        (dict(level=6), "level_invalid"),
        (dict(level=True), "level_invalid"),
        (dict(level=3.0), "level_invalid"),
        (dict(lower_bound=0), "lower_bound_invalid"),
        (dict(yes=1.5), "counts_invalid"),
        (dict(hard=-1), "counts_invalid"),
        (dict(hard=3), "counts_invalid"),
        (dict(medium_or_hard=5), "counts_invalid"),
        (dict(item_statuses={"des_1": "maybe"}), "item_statuses_invalid"),
        (dict(item_statuses={"des_1": ["yes"]}), "item_statuses_invalid"),
        (dict(item_statuses={"a participant line": "yes"}), "item_statuses_invalid"),
        (dict(item_statuses={"del_5": "yes"}), "item_statuses_invalid"),
        (dict(item_statuses=[]), "item_statuses_invalid"),
        (dict(faults={"des_15": "unknown"}), "faults_invalid"),
        (dict(faults={"des_15": 1}), "faults_invalid"),
        (dict(faults={"x": False}), "faults_invalid"),
        (dict(cannot_assess=[dict(item="x", reason="absent_record")]), "cannot_assess_invalid"),
        (dict(cannot_assess=[dict(item="des_1", reason="other")]), "cannot_assess_invalid"),
        (dict(cannot_assess=["des_1"]), "cannot_assess_invalid"),
        (dict(cannot_assess={}), "cannot_assess_invalid"),
    ],
)
def test_a_dimension_cell_outside_the_record_is_refused(changes, code):
    refused(code, dimension_record, cell(**changes), NAMES["description"])


def test_not_assessed_and_cannot_assess_codes_are_kept():
    value = cell(
        item_statuses={"des_1": "not_assessed", "des_15": "cannot_assess"},
        faults={"des_15": "cannot_assess", "des_21": "not_assessed"},
    )
    record = dimension_record(value, NAMES["description"])
    assert record["faults"] == {"des_15": "cannot_assess", "des_21": "not_assessed"}


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        (dict(session_id="A1"), "session_id_invalid"),
        (dict(session_id=str(UUID(int=0xAB)).upper()), "session_id_invalid"),
        (dict(task=3), "task_invalid"),
        (dict(task="1"), "task_invalid"),
        (dict(order_rule="random"), "order_rule_invalid"),
        (dict(dimension_order=list(DIMENSIONS[:3])), "dimension_order_invalid"),
        (dict(dimension_order=[*DIMENSIONS[:3], DIMENSIONS[0]]), "dimension_order_invalid"),
        (dict(packet_sha256="A" * 64), "packet_sha256_invalid"),
        (dict(cells={dim: cell(dim) for dim in DIMENSIONS[:3]}), "dimensions_invalid"),
    ],
)
def test_a_session_entry_outside_the_contract_is_refused(changes, code):
    refused(code, entry, **changes)


def test_pins_must_equal_the_package_pins():
    assert check_pins(RUN_PINS, PINS) == RUN_PINS
    for name in PIN_SHAS:
        refused(f"{name}_mismatch", check_pins, RUN_PINS | {name: "f" * 64}, PINS)
    refused("pins_invalid", check_pins, RUN_PINS | {"extra": "x"}, PINS)
    for sha in ("012345", "0" * 33, "ABCDEF0", 1234567):
        refused("engine_sha_invalid", check_pins, RUN_PINS | {"engine_sha": sha}, PINS)
    refused("model_route_invalid", check_pins, RUN_PINS | {"model_route": ""}, PINS)
    refused(
        "reasoning_effort_invalid",
        check_pins,
        RUN_PINS | {"reasoning_effort": None},
        PINS,
    )
    assert check_pins(RUN_PINS | {"engine_sha": "0123456"}, PINS)["engine_sha"] == "0123456"


@pytest.fixture(scope="module")
def shipped():
    return package_draft13()


def test_bundles_carry_the_label_and_lab_receipts_the_rubric_revision(shipped):
    # L536: the shipped rubric keeps its lab revision; bundles carry the official label.
    assert shipped.rubric.specification["revision"] == RUBRIC_REVISION == "draft_13"
    assert VERSION_LABEL == "recovery_day_v1"


def test_the_package_pins_are_version_pins(shipped):
    assert shipped.pins == version_pins() and set(shipped.pins) == set(PIN_SHAS)
    # The builder combines the run config's facts receipts with the same definition.
    root = _package_root()
    sheets = {f"task{task}": digest(_read(root, path)) for task, path in SHEETS.items()}
    assert facts_sha256(sheets) == version_pins()["facts_sha256"]


def test_the_receipt_render_is_the_render_inside_prompt_sha256(shipped):
    # The prompt check uses the engine_rerun receipt form; version_pins hashes the same
    # render with canonical schemas. Rebuild version_pins' task values from the receipts.
    root = _package_root()
    sheets = {task: _read(root, path) for task, path in SHEETS.items()}
    binding = load_package_binding(
        BINDING, outside_pins={SHEETS[task]: raw for task, raw in sheets.items()}
    )
    tasks = {}
    for task, raw in sheets.items():
        facts = check_facts(shipped.rubric, task, read_json(raw), facts_overlay(binding))
        schemas = {
            dim: wire_schema(schema)
            for dim, schema in generate_prompts(shipped.rubric, facts).schemas.items()
        }
        mine = shipped.renders["draft_13"][f"task{task}"]
        assert {dim: mine[dim]["schema"] for dim in DIMENSIONS} == {
            dim: digest(json.dumps(schemas[dim]).encode()) for dim in DIMENSIONS
        }
        prompt = dict(
            template=mine["template"],
            instructions={dim: mine[dim]["instructions"] for dim in DIMENSIONS},
            schemas={dim: digest(canonical_json(schemas[dim])) for dim in DIMENSIONS},
        )
        tasks[f"task{task}"] = digest(canonical_json(prompt))
    assert digest(canonical_json(tasks)) == version_pins()["prompt_sha256"]


def test_lab_answers_outside_description_came_from_the_draft13_prompts(shipped):
    # The lab runs re-ran Description only and kept the draft 11 answers of the other 3
    # dimensions: their shipped draft 11 render equals the draft 13 render.
    renders = shipped.renders
    for task in ("task1", "task2"):
        older, deployed = renders["draft_11"][task], renders["draft_13"][task]
        same = {key for key, value in deployed.items() if older[key] == value}
        assert same == {"template", "delegation", "discernment", "diligence"}


def lab_config(render, scorer="draft_11"):
    """A run config that re-ran Description with the given render's prompts."""
    receipts = dict(
        template_sha256={task[4:]: value["template"] for task, value in render.items()},
        description_prompt_sha256={
            task[4:]: value["description"]["instructions"] for task, value in render.items()
        },
        description_schema_sha256={
            task[4:]: value["description"]["schema"] for task, value in render.items()
        },
    )
    return dict(scorer=scorer, rerun_dimensions=["description"], rubric=receipts)


def test_the_lab_run_shape_passes_the_shipped_prompt_check(shipped):
    assert shipped.check_prompts(lab_config(shipped.renders["draft_13"]), [1, 2, 1]) is None
    refused(
        "prompt_mismatch_description",
        shipped.check_prompts,
        lab_config(shipped.renders["draft_11"]),
        [1, 2],
    )
    refused(
        "run_scorer_unknown",
        shipped.check_prompts,
        lab_config(shipped.renders["draft_13"], scorer="draft_12"),
        [1],
    )
    refused("task_invalid", shipped.check_prompts, lab_config(shipped.renders["draft_13"]), [3])


def chunks(entries, **changes):
    kwargs = dict(
        lab_run_id="d13des-r1",
        pins=RUN_PINS,
        expected_pins=PINS,
        family_ids=["family-a", "family-b"],
        entries=entries,
    )
    return bundles(**kwargs | changes)


def test_chunks_are_complete_bundles_under_the_size_bound():
    entries = [entry(n) for n in range(1, 8)]
    [whole] = chunks(entries)
    assert whole["format"] == FORMAT and whole["version_label"] == "recovery_day_v1"
    assert whole["source"] == "lab_import" and whole["lab_run_id"] == "d13des-r1"
    assert whole["pins"] == RUN_PINS and whole["family_ids"] == ["family-a", "family-b"]
    assert whole["sessions"] == entries
    limit = chunk_bytes(whole)
    # The size arithmetic is exact: the whole bundle fits its own size and not one byte less.
    assert len(chunks(entries, max_bytes=limit)) == 1
    split = chunks(entries, max_bytes=limit - 1)
    assert len(split) == 2
    single = chunk_bytes(dict(whole, sessions=entries[:1]))
    for bound in (single, single + 1, limit // 3):
        parts = chunks(entries, max_bytes=bound)
        assert [e for part in parts for e in part["sessions"]] == entries
        for part in parts:
            assert chunk_bytes(part) <= bound
            assert {k: v for k, v in part.items() if k != "sessions"} == {
                k: v for k, v in whole.items() if k != "sessions"
            }
        # Greedy: each chunk is full; the next entry would pass the bound.
        for part, following in zip(parts, parts[1:], strict=False):
            grown = dict(part, sessions=[*part["sessions"], following["sessions"][0]])
            assert chunk_bytes(grown) > bound
    # The bound covers the json.dumps default form, which is larger than the written form.
    assert len(json.dumps(whole).encode()) == chunk_bytes(whole)
    refused("entry_too_large", chunks, entries, max_bytes=single - 1)


def test_a_bundle_outside_the_contract_is_refused():
    entries = [entry(1), entry(2)]
    refused("session_repeated", chunks, [entries[0], entries[0]])
    refused("no_sessions", chunks, [])
    changed = dict(entries[1], task=2)
    refused("entry_sha256_mismatch", chunks, [entries[0], changed])
    for families in ([], ["a", "a"], ["a b"], ["x" * 37], [1]):
        refused("family_ids_invalid", chunks, entries, family_ids=families)
    for run in ("", "../x", "-x", "a/b", None):
        refused("lab_run_id_invalid", chunks, entries, lab_run_id=run)
    refused(
        "rubric_sha256_mismatch", chunks, entries, expected_pins=PINS | {"rubric_sha256": "0" * 64}
    )
