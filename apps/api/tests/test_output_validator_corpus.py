"""README: Backend pytest consumes fixtures/output_validator_corpus.json; the browser mirror will consume the same file."""

import json
from pathlib import Path

import pytest

from app.content.output_html_rules import (
    OutputHTMLValidationError,
)
from app.core.output_html import (
    parse_output,
    serialize_output,
)
from app.core.output_html_operations import (
    apply_ops,
)
from app.core.output_html_text import (
    extract_output_text,
    render_output_markdown,
)


CORPUS = json.loads((Path(__file__).parent / 'fixtures/output_validator_corpus.json').read_text())


@pytest.mark.parametrize('case', CORPUS, ids=lambda case: case['name'])
def test_output_validator_parity(case):
    def validate():
        if 'input_html' in case:
            return parse_output(case['input_html'])
        return parse_output(apply_ops(case['base_html'], case['ops']))

    if case['verdict'] == 'refused':
        with pytest.raises(OutputHTMLValidationError) as caught:
            validate()
        assert caught.value.rule == case['refusal_code']
        assert case['canonical_html'] is None
        assert case['extracted_text'] is None
    else:
        root = validate()
        assert case['refusal_code'] is None
        assert serialize_output(root).decode() == case['canonical_html']
        assert render_output_markdown(extract_output_text(root)) == case['extracted_text']
        assert serialize_output(parse_output(case['canonical_html'])).decode() == case['canonical_html']
