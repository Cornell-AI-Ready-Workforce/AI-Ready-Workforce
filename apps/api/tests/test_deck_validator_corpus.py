"""README: Backend pytest and frontend Vitest consume fixtures/deck_validator_corpus.json."""

import json
from pathlib import Path

import pytest

from app.content.deck_html_rules import (
    DeckHTMLValidationError,
)
from app.core.deck_html_operations import (
    apply_ops,
)
from app.core.deck_html import (
    enforce_element_scope,
    extract_deck_text,
    parse_deck,
    render_deck_text,
    serialize_deck,
)


CORPUS = json.loads((Path(__file__).parent / 'fixtures/deck_validator_corpus.json').read_text())


@pytest.mark.parametrize('case', CORPUS, ids=lambda case: case['name'])
def test_deck_validator_parity(case):
    def validate():
        if 'input_html' in case:
            return parse_deck(case['input_html'])
        if len(case['ops']) == 1 and case['ops'][0]['kind'] == 'scoped_save':
            op = case['ops'][0]
            enforce_element_scope(case['base_html'], op['html'], {op['id']})
            return parse_deck(op['html'])
        return parse_deck(apply_ops(case['base_html'], case['ops']))

    if case['verdict'] == 'refused':
        with pytest.raises(DeckHTMLValidationError) as caught:
            validate()
        assert caught.value.rule == case['refusal_code']
        assert case['canonical_html'] is None
        assert case['extracted_text'] is None
    else:
        root = validate()
        assert case['refusal_code'] is None
        assert serialize_deck(root).decode() == case['canonical_html']
        assert render_deck_text(root, extract_deck_text(root)) == case['extracted_text']
