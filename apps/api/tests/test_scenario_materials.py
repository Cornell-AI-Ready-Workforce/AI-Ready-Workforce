from pathlib import Path
import re

import pytest

from app.core.output_html import canonicalize_output
from app.services.scenario_materials import authored_material_content

TEMPLATE = Path(__file__).resolve().parents[1] / "app/resources/output_templates/document.html"
STORED_DECK = Path(__file__).resolve().parents[1] / "fixtures/deck_v1/sample.html"
DECK = {"content_mode": "deck_html_v1", "artifact_type": "html"}
OUTPUT = {"content_mode": "output_html_v1", "artifact_type": "html"}


def test_output_material_is_stored_canonical():
    authored = TEMPLATE.read_text()
    assert authored_material_content(authored, OUTPUT, "materials/attempt_1/memo") == canonicalize_output(authored).decode("utf-8")


def test_invalid_output_material_names_the_rule_and_the_material():
    with pytest.raises(ValueError, match=r"^output_html_invalid:[a-z_]+: materials/attempt_1/memo$"):
        authored_material_content("<script>alert(1)</script>", OUTPUT, "materials/attempt_1/memo")


def test_other_materials_stay_as_authored():
    assert authored_material_content("# Notes", {"artifact_type": "markdown"}, "notes") == "# Notes"


def test_stored_deck_rebuild_stamps_stable_ids_and_canonicalizes_html():
    from app.core.deck_html import canonicalize_deck, parse_deck

    source = re.sub(r' data-id="(?!s1-title")[^"]+"', '', STORED_DECK.read_text())
    first = authored_material_content(source, DECK, "deck", stored=True)
    assert first == authored_material_content(source, DECK, "deck", stored=True)
    assert first == authored_material_content(first, DECK, "deck", stored=True)
    assert first.encode() == canonicalize_deck(first)
    root = parse_deck(first)
    ids = [node.get('data-id') for node in root.iter() if node.get('data-id')]
    assert ids[:6] == ['s1', 's1-title', 's1-e2', 's1-e3', 's2', 's2-e1']
    assert [node.get('data-id') for node in root.iter('section')] == [f's{n}' for n in range(1, 7)]
    assert 's3-e6' in ids  # Notes are the sixth text element on slide 3.
    assert len(ids) == len(set(ids))


def test_stored_deck_rebuild_refuses_invalid_type_or_duplicate_ids():
    source = STORED_DECK.read_text()
    with pytest.raises(ValueError, match="deck_artifact_type"):
        authored_material_content(source, {**DECK, "artifact_type": "document"}, "deck", stored=True)
    duplicate = source.replace('data-id="s2"', 'data-id="s1"')
    collision = source.replace(' data-id="s1-title"', '').replace('data-id="s1-sub"', 'data-id="s1-e1"')
    for body in (duplicate, collision):
        with pytest.raises(ValueError, match="deck_html_invalid:duplicate_id: deck"):
            authored_material_content(body, DECK, "deck", stored=True)
