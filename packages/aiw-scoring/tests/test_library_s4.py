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


@pytest.mark.parametrize(("path", "digest"), [
    ("library/snapshots/s1.json",
     "093931220e82263a17329b2be5f66c1f6f5467c16d9a7028ebc760b6170bc04d"),
    ("library/snapshots/s1-layout.json",
     "a4c17b86ee0697940efa943163702d905e1316c9dc29982bdf7d12ed48695fb4"),
    ("library/snapshots/s2.json",
     "dc8e5ca4be0583c0110af7ece588d675ee11c8769fe55bf48876b401d15bb621"),
    ("library/snapshots/s2-layout.json",
     "7085b4393ee1cbd7418400bc37f8236b60d00e8bc99227097e48d80ec8c99ec4"),
    ("library/snapshots/s3.json",
     "dfef07e5dfd3bcd7afeded2a9099592cc7e801a86c0ac48a8dbf8e2ae0193577"),
    ("library/snapshots/s3-layout.json",
     "d196f4e6c6b67a778bc64188cea344ab006e0df84bb5f7008b14c0f1deace69d"),
    ("rubrics/study1-binding-d15.json",
     "ed3a1fdc5f49818973f1018d24f0e288f366568e514c3200891175e71d1a304d"),
    ("rubrics/study1-draft15-generation.json",
     "2c5226bb98eb97472ccf9f50f74f342e9da2bb9f8842b3f7e17aa3ca0e4fb69e"),
    ("rubrics/study1-draft15-tiers.json",
     "4aab54a287626ce0157da20cdb010502fa9e9edef031f5a98a35f2ce88659114"),
    ("rubrics/study1-draft15.json",
     "7efeb2782e179338a399577b81c8612b2af57504c6fb4969bef2623f5980cdf9"),
    ("steps_v6/discernment-d15-output.txt",
     "82ec8bd851316212e10fb5fed0a9ec4eb55d1c6e7fccae0e51f7d0756261550f"),
    ("steps_v6/discernment-d15-rows.schema.json",
     "3e15710a44fdf33b2f50545b9d7ba97fdfa87eed50602a6ac59efa51a876212d"),
    ("steps_v6/discernment-d15.txt",
     "a7ea4f93e81e4c5f6f297312942990f2412dbb8a972caad02de6f4b218f23b7e"),
    ("steps_v6/template-candidates-d15.txt",
     "7a934762285a6e88df24adc08f35769469306ae7d504a765f6b0807dac4d95c0"),
])
def test_frozen_library_and_draft15_bytes(path, digest):
    assert sha((ROOT / path).read_bytes()) == digest, path


def s4_unit(protected):
    files = selected_files(protected=protected)
    data = json.loads(files[RUBRIC])
    engine = json.loads((ROOT / "rubrics/study1-draft16.json").read_bytes())
    data["candidates_contract"] = engine["candidates_contract"]
    data["owner_locks"] = engine["owner_locks"]
    data.pop("library")
    data["exclude_items"] = engine["exclude_items"]
    files[RUBRIC] = json.dumps(data)
    choice = library_choice_for(compile_unit(files, RUBRIC, BINDING))
    assert choice["snapshot"]["sha256"] == sha((SNAPSHOTS / "s4.json").read_bytes())
    data.pop("exclude_items")
    files[RUBRIC] = json.dumps(dict(data, library=choice))
    return compile_unit(files, RUBRIC, BINDING)


def reasoned(schema):
    return schema["properties"]["dis_rows"]["items"]["properties"]["dis_reasoned"]


@pytest.mark.parametrize("protected", [False, True])
@pytest.mark.parametrize("task", [1, 2])
def test_only_field_four_changes(task, protected):
    before = compile_unit(selected_files(protected=protected), RUBRIC, BINDING)
    after = s4_unit(protected)
    for dim in ("description", "delegation", "diligence"):
        assert request(before, dim, task=task) == request(after, dim, task=task)
    expected = request(before, "discernment", task=task)
    actual = request(after, "discernment", task=task)
    base = ROOT / "steps_v6"
    old, new = [(base / f"discernment-d{draft}.txt").read_text().splitlines(keepends=True)
                for draft in (15, 16)]
    message = expected["messages"][0]
    original = "".join(old[108:124])
    assert message["content"].count(original) == 1
    message["content"] = message["content"].replace(original, "".join(new[108:128]))
    field = reasoned(expected["response_format"]["json_schema"]["schema"])
    supplied = json.loads((base / "discernment-d16-rows.schema.json").read_bytes())
    assert field["description"] != reasoned(supplied)["description"]
    field["description"] = reasoned(supplied)["description"]
    assert json.dumps(actual) == json.dumps(expected)


def test_s4_catalogue_and_export_name():
    from aiw_scoring.library import catalogue, export_library, snapshot_rubric

    name = ("Rejects, corrects or chooses among AI output, and gives a reason "
            "from outside the part it judges")
    for key in ("s3", "s4"):
        snapshot = load_snapshot(key)
        entries = load_entries(snapshot=snapshot)
        spec = snapshot_rubric(snapshot)
        expected = name if key == "s4" else load_entries()["dis_4"]["name"]
        pages = catalogue(entries, snapshot, spec)
        assert pages["dis_4.md"].splitlines()[0] == f"# dis_4: {expected}".encode()
        assert expected.encode() in pages["index.md"]
        rows = export_library(entries, snapshot, spec)["entries"]
        assert next(row["name"] for row in rows if row["id"] == "dis_4") == expected
