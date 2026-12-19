"""s1 joins to literal pre-build prompt and schema SHA256 values for both scenarios.

The literals come from the baseline manifest recorded before the library build. No expected
digest is computed by the build.
"""

import hashlib
import json
import shutil
from dataclasses import replace
from importlib.resources import files
from pathlib import Path

import pytest
from unit_fixture import BINDING, RUBRIC, recovery_day_files

from aiw_scoring.engine_api import compile_unit
from aiw_scoring.engine_request import request_body
from aiw_scoring.engine_score import check_facts, facts_overlay
from aiw_scoring.library import canonical, load_entries, load_snapshot, shipped_rubric
from aiw_scoring.library_assembly import assemble, schemas
from aiw_scoring.prompts import GeneratedPackage
from aiw_scoring.rubric import RubricError
from aiw_scoring.rubric_generation import selected_bytes
from aiw_scoring.rubric_schemas import wire_schema

EXPECTED = {
 "rd_bundle": {
  "task1-delegation": {
   "instructions": "65e9db878cdfdc1e6f25a41888e37cbfd827a88e5465893b8ee178fffff9fd74",
   "schema_canonical": "79aaca4dbc60303a7f2d9fcfa2c5e1a8b5d3244bc519d4861bc114a1c09720f5"
  },
  "task1-description": {
   "instructions": "cb718a2435835f76a0c259a42722daee415b39b2f22cbf9f2d5fbf38af3bf2ce",
   "schema_canonical": "72a4252ae5b11f89247326290203409cdf485b7a7914a6b2022afc44da8a725a"
  },
  "task1-diligence": {
   "instructions": "a14b7688720cd5936b025d75a32ff58e89cf833d3ea56721d0b93a9c4cde3c64",
   "schema_canonical": "0a86099ab3ef7a5fa38d79f504c5e4915c8cb83c5ae20397252f490288717720"
  },
  "task1-discernment": {
   "instructions": "5974ed4c8173102155b13e0f7dfc02e62d8e8703dd49d40e6c45d782f85e400f",
   "schema_canonical": "ffbd1678f8e1e50b403935f6c9a99ef205a4fee8edae627f5796e33123864eaf"
  },
  "task2-delegation": {
   "instructions": "65e9db878cdfdc1e6f25a41888e37cbfd827a88e5465893b8ee178fffff9fd74",
   "schema_canonical": "79aaca4dbc60303a7f2d9fcfa2c5e1a8b5d3244bc519d4861bc114a1c09720f5"
  },
  "task2-description": {
   "instructions": "cb718a2435835f76a0c259a42722daee415b39b2f22cbf9f2d5fbf38af3bf2ce",
   "schema_canonical": "72a4252ae5b11f89247326290203409cdf485b7a7914a6b2022afc44da8a725a"
  },
  "task2-diligence": {
   "instructions": "a14b7688720cd5936b025d75a32ff58e89cf833d3ea56721d0b93a9c4cde3c64",
   "schema_canonical": "0a86099ab3ef7a5fa38d79f504c5e4915c8cb83c5ae20397252f490288717720"
  },
  "task2-discernment": {
   "instructions": "5974ed4c8173102155b13e0f7dfc02e62d8e8703dd49d40e6c45d782f85e400f",
   "schema_canonical": "ffbd1678f8e1e50b403935f6c9a99ef205a4fee8edae627f5796e33123864eaf"
  }
 },
 "acme_ferry": {
  "task1-delegation": {
   "instructions": "657fa5e041cb42fe1f4e4be195b39c0297b834ad07f04965730aede8f09100f9",
   "schema_canonical": "79aaca4dbc60303a7f2d9fcfa2c5e1a8b5d3244bc519d4861bc114a1c09720f5"
  },
  "task1-description": {
   "instructions": "780ec75542ec181f80b8bacadcf858648ee70383c6830ae396e74df5f3ce285a",
   "schema_canonical": "72a4252ae5b11f89247326290203409cdf485b7a7914a6b2022afc44da8a725a"
  },
  "task1-diligence": {
   "instructions": "b88d5dac68291d6c8b337a665d8a285d004e09a0f6c46a770aaf6ef8aa437e72",
   "schema_canonical": "2c7f0e962fd58f63b8fd5636118e254b88710b7d8ee09073a1f5b061eb194218"
  },
  "task1-discernment": {
   "instructions": "a89d3f0e925bf6942fd78190b68a3defcbc8d48578ed530339bf5f71c195b383",
   "schema_canonical": "ffbd1678f8e1e50b403935f6c9a99ef205a4fee8edae627f5796e33123864eaf"
  },
  "task2-delegation": {
   "instructions": "657fa5e041cb42fe1f4e4be195b39c0297b834ad07f04965730aede8f09100f9",
   "schema_canonical": "79aaca4dbc60303a7f2d9fcfa2c5e1a8b5d3244bc519d4861bc114a1c09720f5"
  },
  "task2-description": {
   "instructions": "780ec75542ec181f80b8bacadcf858648ee70383c6830ae396e74df5f3ce285a",
   "schema_canonical": "72a4252ae5b11f89247326290203409cdf485b7a7914a6b2022afc44da8a725a"
  },
  "task2-diligence": {
   "instructions": "b88d5dac68291d6c8b337a665d8a285d004e09a0f6c46a770aaf6ef8aa437e72",
   "schema_canonical": "2c7f0e962fd58f63b8fd5636118e254b88710b7d8ee09073a1f5b061eb194218"
  },
  "task2-discernment": {
   "instructions": "a89d3f0e925bf6942fd78190b68a3defcbc8d48578ed530339bf5f71c195b383",
   "schema_canonical": "ffbd1678f8e1e50b403935f6c9a99ef205a4fee8edae627f5796e33123864eaf"
  }
 }
}

RD_REQUESTS = {
 "task1-delegation": "6146b20a150854cb61069cf82277176e70210edd304c875fddc3c946ca4d1f74",
 "task1-description": "b72102775101a20625d74ed81e9b29e351660717dad966b365973f62daeb59a4",
 "task1-diligence": "16f18ade16a558870b30fadc171bffbb501cd1cedbc1cb3812cecbb85f857fdb",
 "task1-discernment": "edfa170d83f94f1755e5dda1ff889bd01aee511af1681cb03c8a0ba979bcf774",
 "task2-delegation": "2bab3e791ced9091e9cdbe4772f51df944d866eb365403a53366035984d9bc9f",
 "task2-description": "58bd8a06cf07f6de7483dbb220a1d7770c8f403901e33c536a861718bc0ffd16",
 "task2-diligence": "a72fdeafe8e4d7345fbf8e8eb7c9cf2c560733d80a30830dbdea4867a4e75565",
 "task2-discernment": "ebbb4ade3ca753f34f445bb97b73868db77858e650bcbfe579cf116d10427d41"
}

@pytest.mark.parametrize("unit,task,dimension", [
    # Recovery Day pins full requests; Acme pins each dimension and its task activation.
    *(("rd_bundle", task, dimension) for task in (1, 2)
      for dimension in ("description", "delegation", "discernment", "diligence")),
    *(("acme_ferry", 1, dimension)
      for dimension in ("description", "delegation", "discernment", "diligence")),
    ("acme_ferry", 2, "diligence"),
])
def test_snapshot_matches_literal_baseline(unit, task, dimension):
    entries, snapshot, spec = load_entries(), load_snapshot(), shipped_rubric()
    if unit == "rd_bundle":
        resolved = compile_unit(recovery_day_files(), RUBRIC, BINDING)
        spec = resolved.rubric
        facts = check_facts(spec, task, resolved.facts[task], facts_overlay(resolved.binding))
    else:
        path = Path(__file__).parent / "fixtures/library_acme_layout.json"
        fixture = json.loads(path.read_bytes())
        spec = replace(spec, specification={**spec.specification,
                                            "facts_bindings": fixture["facts_bindings"]})
        facts = fixture["facts"][str(task)]
    selected = set(snapshot["frame_sources"])
    selected.update(source for entry in entries.values() for source in entry["judge_sources"])
    joined = assemble(spec, snapshot["layout"], facts, selected)
    wire = {dim: wire_schema(value) for dim, value in schemas(spec, facts, selected, set()).items()}
    key = f"task{task}-{dimension}"
    assert hashlib.sha256(joined[dimension]).hexdigest() == EXPECTED[unit][key]["instructions"]
    schema_sha = hashlib.sha256(canonical(wire[dimension])).hexdigest()
    assert schema_sha == EXPECTED[unit][key]["schema_canonical"]
    properties = snapshot["schema_layout"][dimension]["properties"]
    assert set(wire[dimension]["properties"]) <= set(properties)
    if unit == "rd_bundle":
        package = GeneratedPackage(spec.templates["prompt"], joined, wire)
        content = package.render(dimension,
            facts_sheet=(json.dumps(facts, ensure_ascii=False, indent=1) + "\n").encode(),
            packet=b"FIXED PROBE PACKET\n").decode()
        body = request_body(dimension, [{"role": "user", "content": content}], wire[dimension],
                            model="probe", reasoning_effort="high", nonce="probe")
        assert hashlib.sha256(json.dumps(body).encode()).hexdigest() == RD_REQUESTS[key]


def test_snapshot_layout_and_schema_references_are_complete():
    snapshot, spec = load_snapshot(), shipped_rubric()
    entries = load_entries()
    for dimension, layout in snapshot["schema_layout"].items():
        owned = {field for entry in entries.values() if entry["dimension"] == dimension
                 for field in entry["schema_fields"]}
        frame = set(snapshot["frame_sources"])
        assert set(layout["properties"]) == owned | frame.intersection(layout["properties"])
        for field, owners in layout["properties"].items():
            assert owners == ([] if field in frame else [field])
    for dimension, points in snapshot["insert_points"].items():
        pieces = snapshot["layout"][dimension]
        after = points["judge"]["after_piece"]
        before = points["output"]["before_piece"]
        assert after < before
        assert pieces[after]["owners"]
        assert selected_bytes(spec, pieces[before]["section"]).startswith(b"- cannot_assess_items:")
        assert pieces[before - 1]["owners"] == [points["properties"]["after"]]
        names = list(snapshot["schema_layout"][dimension]["properties"])
        assert names[names.index(points["properties"]["after"]) + 1] == "cannot_assess_items"
        assert points["required"]["after"] == points["properties"]["after"]
        assert b"## Output" in b"".join(selected_bytes(spec, p["section"])
                                        for p in pieces[after + 1:before])
        for point in (points["properties"], points["required"]):
            assert point["after"] in snapshot["schema_layout"][dimension]["properties"]


def test_snapshot_refs_match_installed_pinned_bytes():
    snapshot = load_snapshot()
    package = files("aiw_scoring")
    for key in ("engine_rubric", "generation_plan"):
        pin = snapshot[key]
        path = pin["file"].removeprefix("src/aiw_research/")
        assert hashlib.sha256(package.joinpath(path).read_bytes()).hexdigest() == pin["sha256"]


def test_layout_hash_refuses_tampered_snapshot_bytes(tmp_path):
    directory = files("aiw_scoring").joinpath("schemas/library/snapshots")
    shutil.copytree(str(directory), tmp_path / "snapshots")
    path = tmp_path / "snapshots/s1-layout.json"
    path.write_bytes(path.read_bytes() + b"\n")
    with pytest.raises(RubricError, match="library_layout_hash_mismatch"):
        load_snapshot(root=tmp_path)


@pytest.mark.parametrize("frozen", [False, True])
def test_check_accepts_draft_edits_and_refuses_production_pinned_edits(
    tmp_path, monkeypatch, frozen,
):
    from aiw_scoring import library

    root = tmp_path / "library"
    shutil.copytree(library.library_root(), root)
    monkeypatch.setattr(library, "library_root", lambda: root)
    path = root / "snapshots/s1.json"
    snapshot = json.loads(path.read_bytes())
    assert "status" not in snapshot
    before = path.read_bytes()
    if frozen:
        # A copied production-unit snapshot pin is the immutable comparison value.
        pin = dict(unit_label="production_probe_v1", snapshot={
            "file": "src/aiw_research/schemas/library/snapshots/s1.json",
            "block": "document", "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        })
        (root / "snapshots/production-pins.json").write_text(json.dumps({"s1": pin}))
    assert path.read_bytes() == before
    assert library.main(["check", "--snapshot", "s1"]) == 0
    snapshot["insert_points"]["description"]["judge"]["after_piece"] -= 1
    path.write_text(json.dumps(snapshot, indent=1) + "\n")
    assert library.main(["check", "--snapshot", "s1"]) == (1 if frozen else 0)



def test_s2_uses_its_pinned_engine_for_check_and_export(capsys):
    from aiw_scoring import library

    snapshot = load_snapshot("s2")
    library.check_snapshot(load_entries(), snapshot)
    with pytest.raises(RubricError, match="^library_engine_rubric_pin_mismatch$"):
        library.check_snapshot(load_entries(), snapshot, shipped_rubric())
    assert library.main(["check", "--snapshot", "s2"]) == 0
    assert "s2 verified" in capsys.readouterr().out
    assert library.main(["export", "--snapshot", "s2"]) == 0
    exported = json.loads(capsys.readouterr().out)
    assert exported["snapshot"]["id"] == "s2"
    assert library.main(["check", "--snapshot", "s1"]) == 0
    assert "s1 verified" in capsys.readouterr().out
    assert library.main(["export", "--snapshot", "s1"]) == 0
    assert json.loads(capsys.readouterr().out)["snapshot"]["id"] == "s1"


def test_cli_defaults_to_the_six_item_snapshot(capsys):
    from aiw_scoring import library

    assert library.main(["check"]) == 0
    assert "s3 verified" in capsys.readouterr().out
    assert library.main(["export"]) == 0
    assert json.loads(capsys.readouterr().out)["snapshot"]["id"] == "s3"
