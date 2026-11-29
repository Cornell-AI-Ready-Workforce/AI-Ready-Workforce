"""Unit-owned judge contracts: admission, request bytes, scoring and cards."""

import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest
import unit_fixture
from cards_b_fixture import evidence_block
from library_fixture import library_files
from test_library_validation import world
from unit_fixture import BINDING, RUBRIC, TIERS, sha, unit_with_tiers

from aiw_scoring.cards_b_prompts import step_questions
from aiw_scoring.engine_api import step_tiers
from aiw_scoring.engine_request import build_messages, build_request
from aiw_scoring.engine_score import prepare_session
from aiw_scoring.evidence import derive_evidence
from aiw_scoring.evidence_validation import validate_evidence
from aiw_scoring.prompts import generate_prompts
from aiw_scoring.rubric import RubricError
from aiw_scoring.unit import compile_unit

FIXTURE = Path(__file__).parent / "fixtures/judged_unit"


def judged_files(*, library=True, edit=None):
    files = unit_with_tiers(item=False)
    data = json.loads(files[RUBRIC])
    item = json.loads((FIXTURE / "item.json").read_bytes())
    pins = {}
    for role in ("judge", "output_line", "property"):
        filename = item["files"][role]
        path = f"scenario/judged/{filename}"
        files[path] = (FIXTURE / filename).read_bytes().decode()
        pins[role] = dict(file=path, block="document", sha256=sha(files[path]))
    row = dict(id=item["id"], dimension=item["dimension"], kind=item["kind"],
               source=item["field"], profile="act_ids_none_person",
               policy="nonempty_standard_pending_then_majority",
               judge={"text": pins["judge"], "field": pins["property"],
                      "output_line": pins["output_line"]})
    data["items"].append(row)
    if library:
        data["library"] = json.loads(library_files()[RUBRIC])["library"]
    tiers = json.loads(files[TIERS])
    tiers[row["id"]] = dict(tier="hard", guess=True)
    if edit is not None:
        edit(files, data, row, tiers)
    files[TIERS] = json.dumps(tiers)
    data["tiers"]["sha256"] = sha(files[TIERS])
    binding = json.loads(files[BINDING])
    binding["tier_source"]["sha256"] = sha(files[TIERS])
    files[BINDING], files[RUBRIC] = json.dumps(binding), json.dumps(data)
    return files


def change_text(files, row, role, transform):
    pin = row["judge"][role]
    files[pin["file"]] = transform(files[pin["file"]])
    pin["sha256"] = sha(files[pin["file"]])


def assert_output_order(package, dimension, source, output):
    anchors = {"description": "des_off_topic", "delegation": "del_no_basis_handoffs",
               "discernment": "dis_unreasoned_edits", "diligence": "dil_hand_edits"}
    anchor = anchors[dimension]
    lines = package.instructions[dimension].splitlines(keepends=True)
    output_index = lines.index(output)
    assert lines[output_index - 1].startswith(f"- {anchor} ".encode())
    assert lines[output_index + 1].startswith(b"- cannot_assess_items:")
    schema = package.schemas[dimension]
    for key in ("properties", "required"):
        names = list(schema[key])
        index = names.index(source)
        assert names[index - 1:index + 2] == [anchor, source, "cannot_assess_items"]


@pytest.mark.parametrize("library", [True, False])
def test_judged_unit_item_compiles_scores_and_serves_card(tmp_path, library):
    resolved = compile_unit(judged_files(library=library), RUBRIC, BINDING)
    records, task1, facts = world(tmp_path, resolved)
    package = generate_prompts(resolved.rubric, facts)
    messages = build_messages(resolved.rubric, "description", facts, "")
    request = build_request(resolved.rubric, "description", messages, facts=facts,
                            model="fixture", nonce="fixture")
    raw = package.instructions["description"]
    judge = (FIXTURE / "judge.txt").read_bytes()
    output = (FIXTURE / "output_line.txt").read_bytes()
    assert raw.count(judge) == 1 and raw.count(output) == 1
    assert b"\n\n" + judge + b"\n## Flag" in raw
    assert_output_order(package, "description", "des_ai_role", output)
    assert judge.decode() in "\n".join(message["content"] for message in request["messages"])
    schema = package.schemas["description"]
    assert schema["properties"]["des_ai_role"] == json.loads(
        (FIXTURE / "property.json").read_bytes())
    request_schema = request["response_format"]["json_schema"]["schema"]
    assert request_schema["properties"]["des_ai_role"] == schema["properties"]["des_ai_role"]
    assert "des_ai_role" in schema["required"]
    enum = schema["properties"]["cannot_assess_items"]["items"]["properties"]["item"]["enum"]
    assert enum.count("des_101") == 1
    original = unit_fixture.answers

    def answers(sheet):
        rows = {dim: json.loads(value) for dim, value in original(sheet).items()}
        rows["description"]["des_ai_role"] = ["M1"]
        return {dim: json.dumps(row) for dim, row in rows.items()}

    question = json.loads((FIXTURE / "wording.json").read_bytes())["des_101"]["question"]
    with patch.object(unit_fixture, "answers", answers):
        scored, _, bodies, cards = unit_fixture.score_and_write(
            resolved, records, task1, step_questions() | {"des_101": question})
    item = next(row for row in scored.cells["description"]["items"] if row["id"] == "des_101")
    assert item["status"] == "yes" and item["acts"] == ["M1"]
    card = next(evidence_block(json.dumps(body)) for body in bodies
                if evidence_block(json.dumps(body))["dimension"] == "description")
    assert next(row for row in card["steps"] if row["step_id"] == "des_101")["question"] == question
    assert "description" in cards.cards
    prepared = prepare_session(records, rubric=resolved.rubric, effective=facts,
                               dimension_order=list(scored.cells), task1=task1)
    data = json.loads(answers(facts)["description"])
    data["des_ai_role"] = []
    data["cannot_assess_items"] = [dict(item="des_101", reason="absent_record", ref="MISSING:1",
                                       note="")]
    context = dict(prepared.context, missing_refs=["MISSING:1"])
    assert validate_evidence(resolved.rubric, "description", data, facts, context)[1] == []
    assert derive_evidence(resolved.rubric, "description", data, facts,
                           context)["item_statuses"]["des_101"] == "cannot_assess"


@pytest.mark.parametrize("act,status,error", [
    (None, "no", None),
    ("R3", "no", None),
    ("A1", None, "person_act_kind"),
])
def test_judged_item_keeps_actor_and_timing_rules(tmp_path, act, status, error):
    resolved = compile_unit(judged_files(), RUBRIC, BINDING)
    records, task1, facts = world(tmp_path, resolved)
    prepared = prepare_session(records, rubric=resolved.rubric, effective=facts,
                               dimension_order=list(unit_fixture.DIMS), task1=task1)
    data = json.loads(unit_fixture.answers(facts)["description"])
    data["des_ai_role"] = [act] if act else []
    _, errors = validate_evidence(resolved.rubric, "description", data, facts, prepared.context)
    if error:
        assert any(row["field"].startswith("des_ai_role") and row["error"] == error
                   for row in errors)
    else:
        assert errors == []
        evidence = derive_evidence(resolved.rubric, "description", data, facts, prepared.context)
        assert evidence["item_statuses"]["des_101"] == status


def adapt_dimension(files, data, row, tiers, dimension, neighbour):
    prefix = dimension[:3]
    row.update(id=f"{prefix}_101", source=f"{prefix}_ai_role", dimension=dimension,
           profile="act_rows_none_person",
           policy=("nonempty_failed_turn_inherit_always" if dimension == "discernment"
               else "nonempty_failed_turn_inherit"))
    tiers[row["id"]] = tiers.pop("des_101")
    change_text(files, row, "text", lambda s: re.sub(
        r"\bitem (?!101\b)[0-9]+", f"item {neighbour}", s.replace("des_", prefix + "_"),
        flags=re.IGNORECASE))
    change_text(files, row, "output_line", lambda s: s.replace("des_", prefix + "_").replace(
        "a list of act ids.", "act, one act id per entry."))
    # Reuse the existing row schema and the supplied fixture description, verbatim.
    base = compile_unit(unit_with_tiers(item=False), RUBRIC, BINDING)
    properties = generate_prompts(base.rubric, {}).schemas["discernment"]["properties"]
    prop = properties["dis_reasoned"]
    pin = row["judge"]["field"]
    prop["description"] = json.loads(files[pin["file"]])["description"]
    files[pin["file"]] = json.dumps(prop)
    pin["sha256"] = sha(files[pin["file"]])



@pytest.mark.parametrize("dimension,neighbour", [
    ("delegation", "5"), ("discernment", "1"), ("diligence", "1"),
])
def test_act_rows_judged_item_reaches_each_dimension(tmp_path, dimension, neighbour):
    prefix = dimension[:3]

    def edit(files, data, row, tiers):
        adapt_dimension(files, data, row, tiers, dimension, neighbour)

    files = judged_files(edit=edit)
    resolved = compile_unit(files, RUBRIC, BINDING)
    if dimension == "delegation":
        data = json.loads(files[RUBRIC])
        for item in ("del_6", "del_9"):
            data["library"]["items"].pop(item)
        minimum = compile_unit({**files, RUBRIC: json.dumps(data)}, RUBRIC, BINDING)
        assert sum(dim == dimension for dim, _ in step_tiers(minimum.rubric).values()) == 4
        with pytest.raises(RubricError, match="^unit_dimension_items_minimum$"):
            compile_unit(library_files({"del_6", "del_9"}), RUBRIC, BINDING)
    records, task1, facts = world(tmp_path, resolved)
    package = generate_prompts(resolved.rubric, facts)
    source = f"{prefix}_ai_role"
    assert source in package.schemas[dimension]["required"]
    question = json.loads((FIXTURE / "wording.json").read_bytes())["des_101"]["question"]
    assert question.encode() in package.instructions[dimension]
    output = f"- {source} (item 101): act, one act id per entry.\n".encode()
    assert_output_order(package, dimension, source, output)
    original = unit_fixture.answers

    def answers(sheet):
        rows = {dim: json.loads(raw) for dim, raw in original(sheet).items()}
        rows[dimension][source] = [dict(act="R3")]
        return {dim: json.dumps(value) for dim, value in rows.items()}

    with patch.object(unit_fixture, "answers", answers):
        scored, _, _, cards = unit_fixture.score_and_write(
            resolved, records, task1, step_questions() | {f"{prefix}_101": question})
    assert scored.cells[dimension]["item_statuses"][f"{prefix}_101"] == "yes"
    assert dimension in cards.cards


@pytest.mark.parametrize("role,transform,code", [
    ("text", lambda s: s.replace("### Item 101.", "### Item 102."), "judged_heading"),
    ("text", lambda s: s.replace("des_ai_role)", "des_other)"), "judged_heading"),
    ("text", lambda s: s + "#\n", "judged_heading"),
    ("text", lambda s: s.replace("\n\n", "\n", 1), "judged_text_shape"),
    ("text", lambda s: s.replace("item 2,", "item 99,"), "judged_item_reference"),
    ("text", lambda s: s + "x" * 2500 + "\n", "judged_text_size"),
    ("text", lambda s: s.removesuffix("\n"), "judged_text_newline"),
    ("output_line", lambda s: s.replace("ids.", "ids. "), "judged_output_line"),
    ("output_line", lambda s: s + "\n", "judged_text_newline"),
    ("field", lambda s: "{", "judged_property_invalid"),
    ("field", lambda s: s.replace('"array"', '"string"'), "judged_property_shape"),
    ("field", lambda s: s.replace("Item 101: acts that", "Item 101: acts that" + "x" * 500),
     "judged_property_size"),
])
def test_bad_judged_text_is_refused(role, transform, code):
    files = judged_files(edit=lambda files, data, row, tiers:
                         change_text(files, row, role, transform))
    with pytest.raises(RubricError, match=f"^{code}:des_101$"):
        compile_unit(files, RUBRIC, BINDING)


@pytest.mark.parametrize("key,value,code", [
    ("id", "des_100", "judged_id"),
    ("id", "des_name", "judged_id"),
    ("id", "del_101", "judged_id"),
    ("source", "des_goal", "judged_source_reused"),
    ("source", "des_tone", "judged_field_reused"),
    ("source", "del_new", "judged_field"),
    ("profile", "act_rows_none_person", "judged_source_profile"),
    ("policy", "nonempty_standard_inherit", "judged_item_profile"),
    ("policy", "missing", "judged_item_profile"),
])
def test_bad_judged_contract_is_refused(key, value, code):
    files = judged_files(edit=lambda files, data, row, tiers: row.update({key: value}))
    with pytest.raises(RubricError, match=f"^{code}:{value if key == 'id' else 'des_101'}$"):
        compile_unit(files, RUBRIC, BINDING)


@pytest.mark.parametrize("case,code", [
    ("tier", "judged_tier_missing"),
    ("duplicate", "judged_id"),
    ("unchosen", "judged_item_reference"),
    ("hash", "reference_hash_mismatch"),
    ("dis_13_library", "judged_item_reference"),
    ("dis_13_excluded", "judged_item_reference"),
    ("dil_9_library", "judged_item_reference"),
])
def test_missing_or_reused_judged_contract_is_refused(case, code):
    def edit(files, data, row, tiers):
        if case == "tier":
            tiers.pop(row["id"])
        elif case in ("dis_13_library", "dis_13_excluded", "dil_9_library"):
            dimension = "diligence" if case.startswith("dil") else "discernment"
            neighbour = "9" if dimension == "diligence" else "13"
            adapt_dimension(files, data, row, tiers, dimension, neighbour)
            item = f"{dimension[:3]}_{neighbour}"
            if case.endswith("excluded"):
                data.pop("library")
                data["exclude_items"] = [item]
            else:
                data["library"]["items"].pop(item)
        elif case == "duplicate":
            data["items"].append(dict(row))
        elif case == "unchosen":
            data["library"]["items"].pop("des_2")
        else:
            files[row["judge"]["text"]["file"]] += "\n"
    with pytest.raises(RubricError) as error:
        compile_unit(judged_files(edit=edit), RUBRIC, BINDING)
    assert error.value.code == code


@pytest.mark.parametrize("reference,removed", [
    ("items 3 and 2", "dis_2"),
    ("items 8 to 10", "dis_9"),
    ("items 1, 2 or 4", "dis_4"),
    ("items 6, 7 or 9", "dis_9"),
])
def test_plural_item_references_check_every_number(reference, removed):
    def edit(files, data, row, tiers):
        adapt_dimension(files, data, row, tiers, "discernment", "1")
        change_text(files, row, "text", lambda text: text.replace("item 1,", reference + ",", 1))
        data["library"]["items"].pop(removed)

    with pytest.raises(RubricError, match="^judged_item_reference:dis_101$"):
        compile_unit(judged_files(edit=edit), RUBRIC, BINDING)


@pytest.mark.parametrize("dimension,reference,removed", [
    ("description", "items 2, 6, and 3", "des_3"),
    ("description", "items 2, 6, or 3", "des_3"),
    ("description", "items 2-3", "des_3"),
    ("discernment", "items 2-4", "dis_3"),
    ("discernment", "items 2–4", "dis_3"),
    ("discernment", "items 2 through 4", "dis_3"),
])
def test_oxford_comma_and_range_references_check_every_number(dimension, reference, removed):
    def edit(files, data, row, tiers):
        anchor = "item 2,"
        if dimension != "description":
            adapt_dimension(files, data, row, tiers, dimension, "1")
            anchor = "item 1,"
        change_text(files, row, "text", lambda text: text.replace(anchor, reference + ",", 1))
        data["library"]["items"].pop(removed)

    with pytest.raises(RubricError, match=f"^judged_item_reference:{dimension[:3]}_101$"):
        compile_unit(judged_files(edit=edit), RUBRIC, BINDING)


def test_judged_item_cannot_exclude_itself():
    def edit(files, data, row, tiers):
        data.pop("library")
        data["exclude_items"] = [row["id"]]

    with pytest.raises(RubricError, match="^judged_item_excluded:des_101$"):
        compile_unit(judged_files(edit=edit), RUBRIC, BINDING)
