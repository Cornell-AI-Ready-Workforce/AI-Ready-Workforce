"""Session evidence text helpers that steps_v1 scoring, its feedback chat and pack validation share (L539).

These tests came from the retired moves_v1 test files; the helpers kept their code.
"""
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.session_evidence import catalog_quote_miss, document_text, evidence_text


def test_deck_text_is_its_markdown():
    from app.core.deck_html import canonicalize_deck, deck_html_to_markdown
    from test_candidate_workspace_context import DECK_SMOKE

    deck = canonicalize_deck(DECK_SMOKE.read_text()).decode().replace("<strong>+21</strong>", "<strong>+22</strong>")
    metadata = {"content_mode": "deck_html_v1"}
    expected = deck_html_to_markdown(deck)
    assert document_text(deck, metadata=metadata) == evidence_text(deck, metadata=metadata) == expected
    assert "Notes:" in expected and "<" not in expected


def test_json_bodies_read_one_line_per_leaf_and_never_parse_strings():
    metadata = {"path": "data/payload.json"}
    assert evidence_text({"payload": {"a": 1}}, metadata=metadata) == "payload.a: 1"
    assert evidence_text({"payload": '{"a":1}'}, metadata=metadata) == 'payload: "{\\"a\\":1}"'
    body = {"blocks": [{"block_type": "email_header", "text": "x"}]}
    for project in (evidence_text, document_text):
        assert project(body, metadata={"path": "data/blocks.json"}) == '\nblocks[].block_type: "email_header"\nblocks[].text: "x"'
    email = json.loads((Path(__file__).parent / "fixtures/format_characterization/inputs/email.json").read_text())["content"]
    assert document_text(json.dumps(email), metadata={"path": "data/email.json"}).startswith("From: Jordan Lee")


def test_different_json_values_never_share_text():
    values = [
        {"a": [{"b": {"c": 1}}]}, {"a": {"b": [{"c": 1}]}}, {"a": {"b": {"c": 1}}}, {"a": [{"b": [{"c": 1}]}]},
        {"a.b": {"c": 1}}, {"a[]": {"b": {"c": 1}}}, {"a": {"b.c": 1}}, {"a": [1]}, {"a": ["1"]}, {"a": [[1]]},
        {"a": []}, {"a": {}}, {"a": 12}, {"a": "12"}, {"a": "x y"}, {"a": "x\\u2028y"}, [1], {"": 1},
    ]
    texts = [evidence_text(value, metadata={"path": "data/value.json"}) for value in values]
    assert len(set(texts)) == len(values)


def menu_materials(source_quote):
    blocks = [dict(block_id=f"p{index}", block_type="paragraph", text=text, marks=[], attributes={})
              for index, text in enumerate(("Service", "Unit", "Standard lunch", "per person"))]
    menu = dict(schema_version="document_v1", presentation_type="document", presentation={}, blocks=blocks)
    service = dict(price="12.50", currency="USD", unit="people", source_id="menu", source_quote=source_quote)
    return [SimpleNamespace(id="menu", content=json.dumps(menu), metadata=dict(
                path="menu.md", candidate_visible=True, content_mode="document_v1", presentation_type="document")),
            SimpleNamespace(id="reviewer", content="", metadata=dict(
                path="reviewer/facilitator_key.md", candidate_visible=False,
                price_catalog=dict(version="1.1.0", services={"lunch": service})))]


@pytest.mark.parametrize("quote,miss", [("Standard lunch\nper person", None),
                                        ("| Standard lunch | per person |", "lunch"), ("Standard dinner", "lunch")])
def test_a_catalog_quote_matches_the_frozen_source_text_only(quote, miss):
    assert catalog_quote_miss(menu_materials(quote)) == miss


def test_a_catalog_without_a_services_mapping_is_refused():
    materials = menu_materials("Standard lunch\nper person")
    materials[1].metadata["price_catalog"]["services"] = []
    with pytest.raises(ValueError, match="^price_catalog_services_invalid$"):
        catalog_quote_miss(materials)


def test_catalog_quotes_of_a_converted_source_are_reanchored_to_its_text():
    from app.content.material_blocks import MaterialConversionError
    from app.content.material_conversion import convert_material, reanchored_catalog
    from app.core.source_html import extract_source_text, render_source_text

    menu, reviewer = menu_materials("Standard lunch\nper person")
    menu.content, menu.metadata = convert_material("menu", "Menu.md", menu.content, menu.metadata)
    # Without re-anchoring the frozen quote no longer occurs in the converted source.
    assert catalog_quote_miss([menu, reviewer]) == "lunch"
    texts = {"menu": render_source_text(extract_source_text(menu.content))}
    reviewer.metadata = reanchored_catalog(reviewer.metadata, texts)
    assert reviewer.metadata["price_catalog"]["services"]["lunch"]["source_quote"] == "Standard lunch\n\nper person"
    assert catalog_quote_miss([menu, reviewer]) is None
    with pytest.raises(MaterialConversionError, match="^material_conversion_invalid:catalog_quote:lunch$"):
        reanchored_catalog(menu_materials("Standard dinner")[1].metadata, texts)


def test_frozen_text_mode_is_set_and_restored_explicitly_when_nested():
    from app.content.formats.plain import document_text as plain_text, evidence_text_mode

    body = '{"a": [1, "x"]}'
    with evidence_text_mode(frozen=True):
        assert plain_text(body) == "\nx"
        with evidence_text_mode(frozen=False):
            assert plain_text(body) == 'a[]:\n- 1\n- "x"'
        assert plain_text(body) == "\nx"
    assert plain_text(body) == 'a[]:\n- 1\n- "x"'


@pytest.mark.parametrize("closest, kept", [(["The price is ten dollars for alp."], "Keep it. "), ([], "")])
def test_a_sentence_stays_unless_the_closest_replaced_line_has_it(closest, kept):
    from app.services.session_evidence import bounded_evidence

    tail = ["one", "two", "three"]
    before, after = ["Keep it.", *closest, *tail], ["Keep it. The price is ten dollars for all.", *tail, "Keep it."]
    revisions = [
        dict(revision_id="r1", artifact_id="a", parent_revision_id=None, created_by_actor="system", content="\n".join(before)),
        dict(revision_id="r2", artifact_id="a", parent_revision_id="r1", created_by_actor="candidate", content="\n".join(after)),
    ]
    evidence = bounded_evidence([], [], revisions, [], task_prompt="", final_response="", items=[])
    assert f'"added_lines": {json.dumps(kept + "The price is ten dollars for all." + chr(10))}' in json.dumps(evidence)
