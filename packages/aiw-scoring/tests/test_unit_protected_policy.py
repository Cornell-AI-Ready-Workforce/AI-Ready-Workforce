"""Per-unit evidence policy, item exclusion and unchanged numeric level thresholds."""

import hashlib
import json

import pytest
from test_engine_packet import A1, write_snapshot
from test_engine_score import COHORT, DIMS, Stub, snapshot_rows
from test_protected_packet import attached
from unit_fixture import (
    BINDING,
    RUBRIC,
    answers,
    package_binding,
    recovery_day_files,
    score_and_write,
    sha,
    text,
)

from aiw_scoring.engine_score import effective_facts, score_session
from aiw_scoring.levels import derive_level
from aiw_scoring.rubric import RubricError
from aiw_scoring.unit import compile_unit

OMITTED = ["des_3", "des_20", "del_6", "dis_1", "dil_2"]


def unit(**fields):
    files = recovery_day_files()
    rubric = json.loads(files[RUBRIC])
    rubric.update(fields)
    files[RUBRIC] = json.dumps(rubric)
    return compile_unit(files, RUBRIC, BINDING)


def test_normalized_string_is_a_per_unit_override_and_leaves_the_shared_default():
    bound = unit(protected_match="normalized_string")
    assert bound.rubric.policies["evidence"]["protected_match"] == "normalized_string"
    assert package_binding().rubric.policies["evidence"]["protected_match"] == "exact_string"


def test_unknown_match_policy_is_actionable():
    with pytest.raises(RubricError, match="protected_match"):
        unit(protected_match="fuzzy")


def test_score_session_uses_the_unit_match_policy_and_attachment_events(tmp_path):
    snapshot = write_snapshot(tmp_path / "aiw-run-protected", snapshot_rows())
    records, task1 = packet_inputs(snapshot)
    source = next(row for row in records.artifacts if row["status"] == "source")
    records.events[:] = attached(records.events, artifact=source["artifact_id"])
    records.artifacts.append(dict(source, artifact_id="unprotected", title="sources/Other"))
    records.events[:] = attached(records.events, artifact="unprotected")
    next(
        row
        for row in records.workspace_messages
        if row["role"] == "candidate"
        and row["metadata"].get("interaction_type") != "starting_suggestion"
    )["body"] = "synthetic_protected_token"
    files = recovery_day_files()
    rubric = json.loads(files[RUBRIC])
    rubric["protected_match"] = "normalized_string"
    files[RUBRIC] = json.dumps(rubric)
    binding = json.loads(files[BINDING])
    for row in binding["facts"]:
        path = row["approved"]["file"]
        sheet = json.loads(files[path])
        sheet["sources"].append(
            dict(sheet["sources"][0], id="pre_employment_status", title=source["title"])
        )
        sheet["must_not_share"] = [
            dict(
                id="protected",
                markers=["SYNTHETIC_PROTECTED_TOKEN"],
                source_ids=["pre_employment_status"],
                deliverables=["plan"],
            )
        ]
        files[path] = json.dumps(sheet)
        row["approved"]["sha256"] = sha(files[path])
        effective = effective_facts(sheet, package_binding().binding.overlay)
        row["effective_sha256"] = hashlib.sha256(
            json.dumps(effective, sort_keys=True).encode()
        ).hexdigest()
    files[BINDING] = json.dumps(binding)
    bound = compile_unit(files, RUBRIC, BINDING)
    replies = answers(bound.facts[1])
    diligence = json.loads(replies["diligence"])
    diligence["dil_unshared_removals"] = []
    replies["diligence"] = json.dumps(diligence)

    def run():
        return score_session(
            records,
            facts=bound.facts[1],
            rubric=bound.rubric,
            scenario_id=bound.scenario_id,
            transport=Stub(replies),
            model="synthetic-model",
            reasoning_effort="high",
            dimension_order=DIMS,
            task1=task1,
            sleep=lambda _: None,
            jitter="low",
            budget=None,
            control=None,
            max_workers=1,
        )

    scored = run()
    assert all(cell is not None for cell in scored.cells.values())
    assert scored.context["mns_chat_acts"] == {"protected": ["F1", "M1"]}
    assert scored.cells["diligence"]["gates"]["dil_10"] == dict(status="yes", acts=["F1", "M1"])
    from aiw_scoring.rating_packet import parse_packet

    assert [
        (act["id"], act["label"])
        for act in parse_packet(scored.packet.text)["trace"]
        if act["kind"] == "added_to_chat"
    ] == [("F1", f"Person added {source['title']} to the chat")]
    records.events[:] = [
        event for event in records.events if event["payload"].get("artifact_id") != "unprotected"
    ]
    without_other = run()
    assert scored.packet.text == without_other.packet.text
    assert scored.context["code_facts"] == without_other.context["code_facts"]


def test_a_missing_facts_field_at_binding_compile_is_a_located_rubric_error():
    files = recovery_day_files()
    binding = json.loads(files[BINDING])
    overlay = json.loads(text("schemas/steps_v6/study1-facts-fields.json"))
    for fields in overlay.values():
        del fields["person_only_steps"]
    path = "scenario/missing-field-overlay.json"
    files[path] = json.dumps(overlay)
    binding["overlay"] = dict(file=path, block="document", sha256=sha(files[path]))
    for row in binding["facts"]:
        sheet_path = row["approved"]["file"]
        sheet = json.loads(files[sheet_path])
        sheet.pop("person_only_steps", None)
        files[sheet_path] = json.dumps(sheet)
        row["approved"]["sha256"] = sha(files[sheet_path])
        sheet.update(overlay[str(row["task"])])
        row["effective_sha256"] = sha(json.dumps(sheet, sort_keys=True))
    files[BINDING] = json.dumps(binding)
    with pytest.raises(RubricError, match="^facts_field_missing: person_only_steps$"):
        compile_unit(files, RUBRIC, BINDING)


@pytest.mark.parametrize("omitted", [OMITTED, ["des_3", "des_11"], ["dis_8"], ["dis_8_10"]])
def test_excluded_items_have_no_item_answer_or_card_step(tmp_path, omitted):
    snapshot = write_snapshot(tmp_path / "aiw-run-subset", snapshot_rows())
    records, task1 = packet_inputs(snapshot)
    full = score_and_write(package_binding(), records, task1)
    subset = score_and_write(unit(exclude_items=omitted), records, task1)
    scored, entry, bodies, _ = subset
    absent = set(omitted)
    if "dis_8_10" in absent:
        absent.update(("dis_8", "dis_9", "dis_10"))
    for dim, cell in scored.cells.items():
        assert not absent & cell["item_statuses"].keys()
        assert not absent & {row["id"] for row in cell["items"]}
        assert not absent & entry["dimensions"][dim]["item_statuses"].keys()
        omitted_yes = sum(
            status == "yes"
            for key, status in full[0].cells[dim]["item_statuses"].items()
            if key in absent and key != "dis_8_10"
        )
        assert cell["yes"] == full[0].cells[dim]["yes"] - omitted_yes
    assert full[0].cells["delegation"]["item_statuses"]["del_6"] == "yes"
    for body in bodies:
        evidence = json.loads(
            body["messages"][1]["content"].split("\n## Evidence\n")[1].rsplit("\n## Task\n", 1)[0]
        )
        assert not absent & {step["step_id"] for step in evidence["steps"]}


def packet_inputs(snapshot):
    from aiw_scoring.archive import packet_inputs_from_snapshot

    return packet_inputs_from_snapshot(snapshot, [A1], COHORT)[A1]


@pytest.mark.parametrize(
    "omitted,error",
    [
        (["unknown_item"], "unit_exclude_items_unknown"),
        (["des_1"], "unit_exclude_items_floor"),
        (["del_5", "del_6"], "unit_dimension_items_minimum"),
    ],
)
def test_bad_subsets_are_refused(omitted, error):
    with pytest.raises(RubricError, match=error):
        unit(exclude_items=omitted)


@pytest.mark.parametrize(
    "dimension,tiers,level",
    [
        # Counting is shared; keep every threshold and a top-level probe per dimension.
        ("description", [], 1),
        ("description", ["easy"], 2),
        ("description", ["easy", "medium"], 3),
        ("description", ["easy", "medium", "medium"], 4),
        ("description", ["easy", "easy", "medium", "medium"], 4),
        *((dimension, ["easy", "easy", "medium", "hard"], 5)
          for dimension in ("description", "delegation", "discernment", "diligence")),
    ],
)
def test_all_dimensions_keep_the_count_and_tier_thresholds_after_exclusions(
    dimension, tiers, level
):
    spec = unit(exclude_items=OMITTED).rubric
    items = [dict(id=f"test_{n}", tier=tier, status="yes") for n, tier in enumerate(tiers)]
    result = derive_level(spec, items, True, {}, False, dimension=dimension)
    assert result["level"] == level
