"""Parsing and section mutations use temporary copies, never worktree source edits."""

import hashlib
import json
import re

import pytest
from rubric_fixture import copy_references, inline_document, repin, write_document

from aiw_scoring.rubric import DEFAULT_RUBRIC, RubricError, load_rubric


def write(tmp_path, raw):
    path = tmp_path / "rubric.json"
    path.write_text(raw)
    return path


def encode(document):
    return json.dumps(document, separators=(",", ":"))


def test_duplicate_key_in_valid_document_is_a_parser_error(tmp_path):
    raw = encode(json.loads(DEFAULT_RUBRIC.read_bytes()))
    field = '"scenario_id":"study1"'
    assert raw.count(field) == 1
    raw = raw.replace(field, f"{field},{field}", 1)
    with pytest.raises(RubricError, match="^duplicate_key: scenario_id$"):
        load_rubric(write(tmp_path, raw))


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity", "1e999", "-1e999"])
def test_nonfinite_number_in_valid_document_is_a_parser_error(tmp_path, token):
    raw = encode(json.loads(DEFAULT_RUBRIC.read_bytes()))
    field = '"tolerance":1e-12'
    assert raw.count(field) == 1
    raw = raw.replace(field, f'"tolerance":{token}', 1)
    with pytest.raises(RubricError, match=f"^invalid_json_constant: {re.escape(token)}$"):
        load_rubric(write(tmp_path, raw))


@pytest.mark.parametrize(
    "name", ["DaTa", "DeRiVeD", "LoCkEd", "PaCkEt.Md", "PaNeL-test", ".EnV.backup", "AnSwEr"]
)
def test_forbidden_reference_names_are_case_insensitive(tmp_path, name):
    document = inline_document()
    document["prose"]["description"]["file"] = (
        f"src/aiw_research/schemas/steps_v6/{name}/missing.txt"
    )
    with pytest.raises(RubricError, match="^unsafe_reference:"):
        load_rubric(write_document(tmp_path, document), root=tmp_path)


def test_split_sections_preserve_content_beyond_the_root_size_limit(tmp_path):
    split = load_rubric()
    path = write_document(tmp_path, inline_document())
    document = json.loads(path.read_bytes())
    pin = document["items"]["$include"]
    repin(tmp_path, pin, (tmp_path / pin["file"]).read_bytes() + b" " * 10_000)
    path.write_text(encode(document))
    grown = load_rubric(path, root=tmp_path)
    assert split.specification == grown.specification
    assert split.policies == grown.policies and split.prose == grown.prose
    total = path.stat().st_size
    for name in ("sources", "items", "gates", "records"):
        pin = document[name]["$include"]
        assert grown.receipts[f"{pin['file']}#document"] == pin["sha256"]
        size = (tmp_path / pin["file"]).stat().st_size
        assert size <= 20_000
        total += size
    assert total > 20_000


@pytest.mark.parametrize("mutation", ["hash", "shape", "nested", "size", "unknown"])
def test_section_pins_fail_closed(tmp_path, mutation):
    document = json.loads(DEFAULT_RUBRIC.read_bytes())
    copy_references(inline_document(), tmp_path)
    copy_references(document, tmp_path)
    pin = document["items"]["$include"]
    path = tmp_path / pin["file"]
    raw = path.read_bytes()
    error = "reference_hash_mismatch"
    if mutation == "hash":
        path.write_bytes(raw + b" ")
    else:
        if mutation == "shape":
            raw, error = b"{}", "schema"
        elif mutation == "nested":
            raw, error = encode(document["items"]).encode(), "nested_section_include"
        elif mutation == "size":
            raw, error = raw + b" " * 20_000, "rubric_section_too_large"
        else:
            items = json.loads(raw)
            items[0]["unexpected"] = True
            raw, error = encode(items).encode(), "schema"
        path.write_bytes(raw)
        pin["sha256"] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(RubricError, match=f"^{error}:"):
        load_rubric(write(tmp_path, encode(document)), root=tmp_path)


@pytest.mark.parametrize("location", ["source_profiles", "item_profiles"])
def test_writes_citation_prefix_is_refused_at_load(tmp_path, location):
    document = inline_document()
    copy_references(document, tmp_path)
    reference = next(row["pin"] for row in document["templates"] if row["kind"] == "policies")
    policies = json.loads((tmp_path / reference["file"]).read_bytes())
    profile = (
        "writes_none_person" if location == "source_profiles" else "instruction_standard_inherit"
    )
    policies[location][profile]["filters"].append("ai_message_only")
    repin(tmp_path, reference, encode(policies).encode())
    with pytest.raises(RubricError, match="^citation_prefix_writes$"):
        load_rubric(write_document(tmp_path, document), root=tmp_path)
