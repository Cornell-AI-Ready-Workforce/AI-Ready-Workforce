"""The packet primary source (S10 Goal 4): deck-smoke keeps it at inputs/, not sources/."""

import dataclasses
import hashlib

import pytest
from binding_fixture import write_binding
from test_engine_request import facts_for
from test_packets import render, trace

from aiw_scoring.packets import render_packet
from aiw_scoring.rating_packet import parse_packet
from aiw_scoring.rubric import RubricError
from aiw_scoring.scenario_binding import RESERVED_SOURCE_LABELS, load_binding

DECK = "inputs/workforce_brief.md"
LABEL = "Workforce records"
SEED = "Plan a synthetic meeting."
SHEETS = {task: facts_for(task) for task in (1, 2)}


def deck(material="workforce_brief", reason="system_seed", brief_material="workforce_brief"):
    """test_packets.trace with a deck-smoke-shaped primary source."""
    synthetic = trace()
    primary = dict(label=LABEL)
    if brief_material is not None:
        primary["material_id"] = brief_material
    synthetic.session["policy"]["cowork_brief"]["primary_source"] = primary
    synthetic.artifacts["source"]["title"] = DECK
    synthetic.revisions["aaaa"].update(
        creation_reason=reason, metadata=dict(path=DECK, material_id=material)
    )
    return synthetic


def body(path, text):
    return f"### Request email: {path}\n\n```text\n{text}\n```"


def test_the_deck_smoke_primary_source_renders():
    text, stats = render(deck())
    assert f"| Request email | {DECK} |" in text
    assert body(DECK, SEED) in text
    assert "MISSING: request email" not in text and "request" not in stats.missing


@pytest.mark.parametrize(
    "change", [dict(material="other"), dict(reason="import"), dict(brief_material=None)]
)
def test_without_a_seed_of_the_brief_material_the_legacy_line_stays(change):
    text, stats = render(deck(**change))
    assert f"| Request email | sources/{LABEL} |" in text
    assert f"### Request email: sources/{LABEL}\n\nMISSING: request email sources/{LABEL}" in text
    assert stats.missing["request"] == 1


def test_the_sources_label_title_wins_over_the_material_id():
    synthetic = deck()
    synthetic.artifacts["named"] = dict(
        artifact_id="named", title=f"sources/{LABEL}", status="source"
    )
    synthetic.revisions["dddd"] = dict(
        revision_id="dddd", artifact_id="named", creation_reason="system_seed", content="Named."
    )
    text, _ = render(synthetic)
    assert f"| Request email | sources/{LABEL} |" in text
    assert body(f"sources/{LABEL}", "Named.") in text


def titled_with_material():
    synthetic = trace()
    synthetic.session["policy"]["cowork_brief"]["primary_source"]["material_id"] = "request"
    synthetic.revisions["aaaa"]["metadata"] = dict(material_id="request")
    return synthetic


def untitled():
    synthetic = trace()
    synthetic.artifacts["source"]["title"] = "sources/Other"
    return synthetic


# sha256 of the packet text with packets.py before S10.
LEGACY = dict(
    titled=(trace, "3ce4c048cfa17636f6674fac120751bea234abb13358732e6f5c3eb57983503c"),
    titled_with_material=(
        titled_with_material,
        "3ce4c048cfa17636f6674fac120751bea234abb13358732e6f5c3eb57983503c",
    ),
    untitled=(untitled, "cec56c45d008a7310373f066b84747a57a8161175f78c9525e0f8099c2c41156"),
    other_material=(
        lambda: deck(material="other"),
        "a9291318510988db7595ab6787ee249b6d1937f7404284940988bf912f4117d1",
    ),
)


@pytest.mark.parametrize("case", LEGACY)
def test_packets_without_the_new_lookup_keep_their_bytes(case):
    build, expected = LEGACY[case]
    text, _ = render(build())
    assert hashlib.sha256(text.encode()).hexdigest() == expected


# L518: a binding may name the primary source; the label replaces "Request email" in the header
# row, the brief heading and its MISSING line.
@pytest.mark.parametrize("label", ["Workforce brief", "Request email"])
def test_the_source_label_names_the_primary_source(label):
    text, stats = render_packet(
        deck(), "synthetic-session", 1, "Diligence", "synthetic", None, label
    )
    assert f"| {label} | {DECK} |" in text
    assert f"### {label}: {DECK}\n\n```text\n{SEED}\n```" in text
    assert ("Request email" in text) == (label == "Request email")
    parsed = parse_packet(text)
    assert parsed["request_email"] == DECK
    assert parsed["brief"]["email"] == {"title": DECK, "body": SEED}
    missing, _ = render_packet(
        deck(material="other"), "synthetic-session", 1, "Diligence", "synthetic", None, label
    )
    assert f"### {label}: sources/{LABEL}\n\nMISSING: {label.lower()} sources/{LABEL}" in missing
    assert parse_packet(missing)["header_notes"] == [f"MISSING: {label.lower()} sources/{LABEL}"]


def test_the_default_label_is_the_study1_one():
    assert (
        render(deck())[0]
        == render_packet(
            deck(), "synthetic-session", 1, "Diligence", "synthetic", None, "Request email"
        )[0]
    )


@pytest.mark.parametrize(
    "label,code",
    [
        ("Workforce brief", None),
        ("workforce brief", "binding_schema_invalid"),
        ("Brief | x", "binding_schema_invalid"),
        ("Brief: x", "binding_schema_invalid"),
        ("", "binding_schema_invalid"),
        ("A" * 65, "binding_schema_invalid"),
    ],
)
def test_the_binding_label_is_a_plain_name(tmp_path, label, code):
    path = write_binding(tmp_path, SHEETS, source_exclusions=[], primary_source_label=label)
    if code is None:
        assert load_binding(path, root=tmp_path).specification["primary_source_label"] == label
    else:
        with pytest.raises(RubricError, match=f"^{code}$"):
            load_binding(path, root=tmp_path)


def test_a_packet_with_no_brief_heading_parses_the_study1_header_row():
    header = "| Field | Value |\n|---|---|\n| Request email | sources/Request |\n"
    assert parse_packet(header)["request_email"] == "sources/Request"


# Fix round 1: a label equal to a header key, in any case, would overwrite that row or be
# skipped by parse_packet ("Task" gave task None, "Facts sheet" came back as request_email).
@pytest.mark.parametrize(
    "label",
    ["Field", "Session", "Session record", "Task", "Task brief", "Dimension order", "Facts sheet",
     "Facts Sheet"],
)
def test_a_packet_header_key_is_not_a_source_label(tmp_path, label):
    path = write_binding(tmp_path, SHEETS, source_exclusions=[], primary_source_label=label)
    with pytest.raises(RubricError, match="^binding_primary_source_label_reserved$"):
        load_binding(path, root=tmp_path)


def test_the_reserved_labels_are_the_packet_header_keys():
    synthetic = dataclasses.replace(trace(), session=None)
    text, _ = render_packet(synthetic, "s", 1, "Diligence", "synthetic", None, "Workforce brief")
    rows = [row for row in text.split("\n\n")[1].split("\n") if row != "|---|---|"]
    keys = {row.split(" | ")[0].removeprefix("| ").lower() for row in rows}
    assert keys == RESERVED_SOURCE_LABELS | {"workforce brief"}
