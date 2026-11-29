"""Document construction and refusal capture shared by output validator tests."""

import pytest

from app.content.output_html_rules import OutputHTMLValidationError
from app.core.output_html import parse_output


def doc(body: str, style: str = '') -> str:
    return ('<!DOCTYPE html><html lang="en" data-doc-version="1" data-profile="document"><head>'
            f'<meta charset="utf-8"><title>T</title><style>{style}</style></head><body><main data-doc>'
            f'{body}</main></body></html>')


def refusal(source: str, **kwargs) -> OutputHTMLValidationError:
    with pytest.raises(OutputHTMLValidationError) as caught:
        parse_output(source, **kwargs)
    return caught.value
