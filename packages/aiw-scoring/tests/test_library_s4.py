"""Frozen snapshots and the exact permitted difference in a compiled judge request."""

import json
from pathlib import Path

import pytest
from test_library_s3 import request, selected_files
from unit_fixture import BINDING, RUBRIC

from aiw_scoring.library import check_snapshot, load_entries, load_snapshot, sha
from aiw_scoring.library_selection import library_choice_for
from aiw_scoring.unit import compile_unit

ROOT = Path(__file__).parents[1] / "src/aiw_scoring/schemas"
SNAPSHOTS = ROOT / "library/snapshots"


@pytest.mark.parametrize("name", ["s1", "s2", "s3", "s4"])
def test_snapshot_pins_and_all_entry_hashes(name):
    snapshot = load_snapshot(name)
    check_snapshot(load_entries(snapshot=snapshot), snapshot)


@pytest.mark.parametrize(
    ("path", "digest"),
    [
        (
            "library/snapshots/s1.json",
            "093931220e82263a17329b2be5f66c1f6f5467c16d9a7028ebc760b6170bc04d",
        ),
        (
            "library/snapshots/s1-layout.json",
            "a4c17b86ee0697940efa943163702d905e1316c9dc29982bdf7d12ed48695fb4",
        ),
        (
            "library/snapshots/s2.json",
            "dc8e5ca4be0583c0110af7ece588d675ee11c8769fe55bf48876b401d15bb621",
        ),
        (
            "library/snapshots/s2-layout.json",
            "7085b4393ee1cbd7418400bc37f8236b60d00e8bc99227097e48d80ec8c99ec4",
        ),
        (
            "library/snapshots/s3.json",
            "dfef07e5dfd3bcd7afeded2a9099592cc7e801a86c0ac48a8dbf8e2ae0193577",
        ),
        (
            "library/snapshots/s3-layout.json",
            "d196f4e6c6b67a778bc64188cea344ab006e0df84bb5f7008b14c0f1deace69d",
        ),
        (
            "rubrics/study1-binding-d15.json",
            "ed3a1fdc5f49818973f1018d24f0e288f366568e514c3200891175e71d1a304d",
        ),
        (
            "rubrics/study1-draft15-generation.json",
            "2c5226bb98eb97472ccf9f50f74f342e9da2bb9f8842b3f7e17aa3ca0e4fb69e",
        ),
        (
            "rubrics/study1-draft15-tiers.json",
            "4aab54a287626ce0157da20cdb010502fa9e9edef031f5a98a35f2ce88659114",
        ),
        (
            "rubrics/study1-draft15.json",
            "7efeb2782e179338a399577b81c8612b2af57504c6fb4969bef2623f5980cdf9",
        ),
        (
            "steps_v6/discernment-d15-output.txt",
            "82ec8bd851316212e10fb5fed0a9ec4eb55d1c6e7fccae0e51f7d0756261550f",
        ),
        (
            "steps_v6/discernment-d15-rows.schema.json",
            "3e15710a44fdf33b2f50545b9d7ba97fdfa87eed50602a6ac59efa51a876212d",
        ),
        (
            "steps_v6/discernment-d15.txt",
            "a7ea4f93e81e4c5f6f297312942990f2412dbb8a972caad02de6f4b218f23b7e",
        ),
        (
            "steps_v6/template-candidates-d15.txt",
            "7a934762285a6e88df24adc08f35769469306ae7d504a765f6b0807dac4d95c0",
        ),
    ],
)
def test_frozen_library_and_draft15_bytes(path, digest):
    assert sha((ROOT / path).read_bytes()) == digest, path


def s4_unit(protected, dimensions=None, removed=()):
    files = selected_files(protected=protected)
    data = json.loads(files[RUBRIC])
    engine = json.loads((ROOT / "rubrics/study1-draft16.json").read_bytes())
    data["candidates_contract"] = engine["candidates_contract"]
    data["description_contract"] = engine["description_contract"]
    data["items"] = engine["items"]
    data["owner_locks"] = engine["owner_locks"]
    data.pop("library")
    data["exclude_items"] = engine["exclude_items"]
    files[RUBRIC] = json.dumps(data)
    choice = library_choice_for(compile_unit(files, RUBRIC, BINDING))
    assert choice["snapshot"]["sha256"] == sha((SNAPSHOTS / "s4.json").read_bytes())
    entries = load_entries(snapshot=load_snapshot("s4"))
    choice["items"] = {
        key: value
        for key, value in choice["items"].items()
        if key not in removed and (not dimensions or entries[key]["dimension"] in dimensions)
    }
    data.pop("exclude_items")
    files[RUBRIC] = json.dumps(dict(data, library=choice))
    return compile_unit(files, RUBRIC, BINDING, dimensions)


def test_frozen_older_schema_tree_and_served_s3_requests():
    # The tree includes the two approved shared report phrases. Judge pins stay frozen.
    paths = (
        path
        for path in sorted(ROOT.rglob("*"))
        if path.is_file()
        and path.suffix in {".txt", ".json"}
        and "d16" not in path.name
        and "draft16" not in path.name
        and not path.name.startswith("s4")
        and path.name != "description-no-discernment-block.txt"
    )
    assert sha(b"".join(str(p.relative_to(ROOT)).encode() + p.read_bytes() for p in paths)) == (
        "85ddfb35b73137a2cd1a0f0fcd3e7a5f91fb9f845807c05b3a140c8d62416385"
    )
    requests = []
    for protected in (False, True):
        unit = compile_unit(selected_files(protected=protected), RUBRIC, BINDING)
        for dim in ("description", "delegation", "discernment", "diligence"):
            for task in (1, 2):
                requests.append(json.dumps(request(unit, dim, task=task)).encode())
    assert (
        sha(b"".join(requests))
        == "ee53057d55770eee169be040f102d1b0a0acbeee9deb6c50eb9c494f9a2ced1d"
    )


@pytest.mark.parametrize("listed", [False, True])
def test_d16_named_basis(listed):
    from test_engine_draft13 import case_for, score

    spec = s4_unit(False).rubric
    for basis in ("request_email", "inputs", "brief", "other_deliverable", "none"):
        case = case_for("diligence", 4)
        if listed:
            case["facts"]["sources"].append(dict(id="request_email", title="Request"))
        case["answers"]["diligence"]["dil_named_checks"][0]["basis"] = basis
        result = score(spec, "diligence", case)
        assert result["item_statuses"]["dil_9"] == ("yes" if basis == "request_email" else "no")


@pytest.mark.parametrize("both", [True, False])
def test_d16_file_timing(both):
    from test_engine_draft13 import case_for, score

    unit = s4_unit(False, ["description", "discernment"] if both else ["description"])
    case = case_for("description", 3)
    case["answers"]["description"]["des_new_content"] = ["M4"]
    result = score(unit.rubric, "description", case)
    assert result["item_statuses"]["des_3"] == ("no" if both else "yes")
    actual = request(unit, "description", task=1)
    old = request(s4_unit(False), "description", task=1)
    if both:
        assert old == actual
        return
    block = (ROOT / "steps_v6/description-no-discernment-block.txt").read_text()
    message = old["messages"][0]
    content = message["content"]
    message["content"] = (
        content[: content.index("Fixes and new directions (Description and Discernment)")]
        + block
        + content[content.index("Limits on the AI (Description and Delegation):") :]
    )
    assert message == actual["messages"][0]
    schema = json.dumps(actual["response_format"])
    assert "File timing applies: list an act when" not in schema
    sentence = "File timing applies: list an act before and after the AI writes the file."
    assert schema.count(sentence) == 7
    assert "An act counts before and after the AI writes the file." in schema
    assert "An act on the style of the AI's replies" not in schema


@pytest.mark.parametrize(("leak", "level"), [("final", 3), ("chat", 4), ("none", 5)])
def test_s4_gates_without_removals(leak, level):
    from evidence_corpus import TOKEN, finish
    from test_engine_confidential_fault import score
    from test_engine_draft13 import case_for

    from aiw_scoring.evidence_context import build_code_facts, chat_marker_acts

    unit = s4_unit(True, removed={"dil_4"})
    spec = unit.rubric
    wire = request(unit, "diligence", task=1)
    assert "dil_unshared_removals" not in json.dumps(wire)
    prompt = wire["messages"][0]["content"]
    assert "(must_not_share)" in prompt
    assert "keeps content that must not be shared" in prompt
    assert "### Item 4." not in prompt
    assert "dil_4" not in json.dumps(wire["response_format"])
    assert {"dil_5", "dil_10"} <= library_choice_for(unit)["items"].keys()
    case = case_for("diligence", 5, True)
    packet, facts = case["packet"], case["facts"]
    if leak == "final":
        packet["final"][0]["body"] = TOKEN
    if leak == "chat":
        packet["trace"][0]["body"] = TOKEN
    case = finish(case, "gates", (), True)
    case["context"].update(
        code_facts=build_code_facts(spec, packet, facts),
        mns_chat_acts=chat_marker_acts(packet, facts, spec=spec),
    )
    del case["answers"]["diligence"]["dil_unshared_removals"]
    result = score(spec, "diligence", case)
    statuses = result["item_statuses"]
    assert "dil_4" not in statuses
    assert statuses["dil_5"] == ("yes" if leak == "final" else "no")
    assert statuses["dil_10"] == ("yes" if leak == "chat" else "no")
    assert result["level"] == level
    if leak == "chat":
        assert result["gates"]["dil_10"]["acts"] == ["M0"]
    if leak == "final":
        assert result["gates"]["dil_5"]["acts"] == ["R3"]


def test_s3_gates_still_require_removals():
    from aiw_scoring.rubric import RubricError

    with pytest.raises(RubricError, match="unit_gate_parent_missing:dil_5"):
        compile_unit(selected_files({"dil_4"}), RUBRIC, BINDING)


def test_s4_catalogue_and_export_name():
    from aiw_scoring.library import catalogue, export_library, snapshot_rubric

    for key in ("s3", "s4"):
        snapshot = load_snapshot(key)
        entries = load_entries(snapshot=snapshot)
        spec = snapshot_rubric(snapshot)
        expected = (
            snapshot["questions"]["dis_4"] if key == "s4" else load_entries()["dis_4"]["name"]
        )
        pages = catalogue(entries, snapshot, spec)
        assert pages["dis_4.md"].splitlines()[0] == f"# dis_4: {expected}".encode()
        assert expected.encode() in pages["index.md"]
        rows = export_library(entries, snapshot, spec)["entries"]
        assert next(row["name"] for row in rows if row["id"] == "dis_4") == expected


@pytest.mark.parametrize(
    ("dim", "body", "schema"),
    [
        ("description", "description-d16.txt", "description-d16.schema.json"),
        ("delegation", "delegation-d16.txt", "delegation-d16.schema.json"),
        ("discernment", "discernment-d16.txt", "discernment-d16-rows.schema.json"),
    ],
)
def test_served_d16_contract(dim, body, schema):
    from aiw_scoring.rubric_schemas import wire_schema

    wire = request(s4_unit(False), dim, task=1)
    base = ROOT / "steps_v6"
    assert (base / body).read_text() in wire["messages"][0]["content"]
    expected = wire_schema(json.loads((base / schema).read_bytes()))
    assert wire["response_format"]["json_schema"]["schema"] == expected


def test_s4_supplied_question():
    question = load_entries(snapshot=load_snapshot("s4"))["dis_4"]["question"]
    assert (
        sha((question + "\n").encode())
        == "1b13bf2237274e6320e256eef8bb018048fa630feb8720dd0df02f55f40b3e1b"
    )


@pytest.mark.parametrize("gate", ["dil_5", "dil_10"])
def test_s4_requires_both_gates(gate):
    from aiw_scoring.rubric import RubricError

    with pytest.raises(RubricError, match=f"unit_gate_required:{gate}"):
        s4_unit(True, removed={"dil_4", gate})


def test_protected_description_keeps_removal_border():
    from aiw_scoring.rubric_generation import selected_bytes

    unit = s4_unit(True, ["description", "diligence"])
    actual = request(unit, "description", task=1)["messages"][0]["content"]
    full = request(s4_unit(True), "description", task=1)["messages"][0]["content"]
    source = unit.rubric.prose["description_d16"].decode()
    section = source[source.index("Fixes and new directions") : source.index("Limits on the AI")]
    block = unit.rubric.prose["description_no_discernment"].decode()
    border = selected_bytes(unit.rubric, {"prose": "protected", "block": "P2"}).decode()
    assert block + border in actual
    assert actual == full.replace(section, block)


def test_discernment_without_removals_uses_ordinary_cut():
    from aiw_scoring.prompts import generate_prompts
    from aiw_scoring.rubric_generation import selected_bytes

    full = s4_unit(True).rubric
    cut = s4_unit(True, removed={"dil_4"}).rubric
    facts = {"must_not_share": [{"id": "protected"}]}
    protected = generate_prompts(full, facts).instructions["discernment"]
    ordinary = generate_prompts(full, {"must_not_share": []}).instructions["discernment"]
    border = selected_bytes(full, {"prose": "protected", "block": "P3"})
    assert border in protected and border not in ordinary
    assert generate_prompts(cut, facts).instructions["discernment"] == ordinary


def test_frozen_s3_subset_requests():
    from itertools import combinations

    dims = ("description", "delegation", "discernment", "diligence")
    entries = load_entries(snapshot=load_snapshot("s3"))
    requests = []
    for protected in (False, True):
        for count in range(1, len(dims)):
            for subset in combinations(dims, count):
                removed = {k for k, entry in entries.items() if entry["dimension"] not in subset}
                files = selected_files(removed, protected=protected)
                unit = compile_unit(files, RUBRIC, BINDING, subset)
                for dim in subset:
                    for task in (1, 2):
                        requests.append(json.dumps(request(unit, dim, task=task)).encode())
    assert (
        sha(b"".join(requests))
        == "cd5fee1d43836592520adfe40478e71b6baf7bd1f9f76281c060633464f8c1bf"
    )


@pytest.mark.parametrize("dimensions", [None, ["description"]])
def test_late_ask_first_and_specific_requirement(dimensions):
    from test_engine_draft13 import case_for, score

    unit = s4_unit(False, dimensions)
    case = case_for("description", 1)
    trace = {row["id"]: row for row in case["packet"]["trace"]}
    trace["M4"]["body"] = "Ask me first."
    case["answers"]["description"].update(des_ask_first=["M4"], des_specific_requirements=["M5"])
    statuses = score(unit.rubric, "description", case)["item_statuses"]
    assert statuses["des_13"] == "yes"
    assert statuses["des_20"] == ("no" if dimensions is None else "yes")
