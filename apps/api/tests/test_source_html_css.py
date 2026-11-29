from __future__ import annotations

import sys

import pytest

from app.content.source_html_rules import SourceHTMLValidationError
from app.core import source_html_css
from app.core.source_html import validate_source_html

PREFIX = '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'


def source(body: str = '<p>Text</p>', head: str = '') -> str:
    return f'{PREFIX}<title>Source</title>{head}\n</head>\n<body>\n{body}\n</body>\n</html>\n'


def refusal(content: str) -> str:
    with pytest.raises(SourceHTMLValidationError) as caught:
        validate_source_html(content)
    return caught.value.rule


@pytest.mark.parametrize('body, head', [
    ('', '<style>h1{color:#1f6f5c}</style>'),
    ('<p style="color: rgb(31 111 92)">x</p>', ''),
    ('', '<style>.x{border:1px solid red}</style>'),
    ('', r'<style>.x{color:r\65 d}</style>'),
    ('', '<style>.x{color:Canvas}</style>'),
    ('', '<style>.x{border-color:ThreeDFace}</style>'),
    ('<p style="color:r\\65&#13;&#10;d">x</p>', ''),
    ('<svg><style>.x{fill:r&#x65;d}</style></svg>', ''),
    ('', '<style>.x{mask-image:linear-gradient(black, transparent)}</style>'),
    ('', '<style>.x{filter:drop-shadow(0 0 2px black)}</style>'),
    ('', '<style>:root{--brand:#0a5}</style>'),
    ('', '<style>:root{--doc-accent:var(--chart-2)}</style>'),
    ('', '<style>.x{color:var(--brand, black)}</style>'),
    ('', '<style>@media (prefers-color-scheme: dark){.x{background:hsl(0 0% 10%)}}</style>'),
    ('<svg><rect style="fill:var(--chart-1)" stroke="#000"></rect></svg>', ''),
    # Paint attributes are refused even with a token; the CSS form is the accepted one.
    ('<svg><rect fill="var(--chart-1)"></rect></svg>', ''),
    ('<table bgcolor="white"><tr><td>x</td></tr></table>', ''),
    ('<font color="red">x</font>', ''),
    ('<table bordercolor="red"><tr><td>x</td></tr></table>', ''),
    # SVG 2 lists text-decoration as a presentation attribute; Chromium applies its colour.
    ('<svg><text text-decoration="underline red">x</text></svg>', ''),
    ('<math><mi mathcolor="red">x</mi></math>', ''),
    ('<math><mrow mathbackground="var(--doc-bg)"><mi>x</mi></mrow></math>', ''),
    ('', '<style>@font-palette-values --brand{font-family:Brand;override-colors:0 red}</style>'),
    ('', '<style>@property --doc-accent{syntax:"<color>";inherits:true;initial-value:var(--chart-1)}</style>'),
    ('', '<style>@property --chart-1{syntax:"*";inherits:true}</style>'),
], ids=['hex', 'rgb-style-attr', 'named', 'escaped-name', 'system', 'deprecated-system', 'crlf-escaped-name',
        'svg-style-entity-name', 'gradient', 'drop-shadow', 'custom-property-hex', 'token-override', 'var-fallback',
        'nested-media', 'svg-paint-literal', 'svg-paint-token', 'bgcolor', 'font-color', 'table-bordercolor', 'svg-text-decoration', 'mathcolor',
        'mathbackground-token', 'font-palette-override', 'property-doc-token', 'property-chart-token'])
def test_colour_literals_refuse(body, head):
    assert refusal(source(body, head)) == 'source_color_literal'


@pytest.mark.parametrize('body, head', [
    ('', '<style>:root{--brand:red} p{color:var(--brand)}</style>'),
    ('', '<style>:root{--brand:red;--accent:var(--brand)} p{border-color:var(--accent)}</style>'),
    ('<p style="color:var(--brand)">x</p>', '<style>:root{--brand:navy}</style>'),
    ('', '<style>:root{--brand:red} .x{mask-image:linear-gradient(var(--brand), transparent)}</style>'),
    ('', "<style>@property --brand{syntax:'<color>';inherits:true;initial-value:red} p{color:var(--brand)}</style>"),
    ('', '<style>:root{--c:red} @font-palette-values --p{font-family:Brand;override-colors:0 var(--c)}</style>'),
], ids=['direct', 'alias', 'across-style-attribute', 'gradient-argument', 'registered-initial-value',
        'font-palette-override'])
def test_colour_names_read_through_custom_properties_refuse(body, head):
    assert refusal(source(body, head)) == 'source_color_literal'


@pytest.mark.parametrize('css', [
    '.x{font-family:Arial Black, sans-serif} .y{font:600 14px Gold, serif}',
    '@keyframes tomato{to{opacity:1}} .x{animation:tomato 2s linear}',
    '.x{counter-reset:navy} .x li{counter-increment:navy}',
    '.x{transition:background 0.2s, color 0.2s}',
    ':root{--font:Arial Black;--motion:tomato} p{font-family:var(--font);animation-name:var(--motion);color:var(--doc-fg)}',
], ids=['font-names', 'animation-name', 'counter-names', 'property-names', 'custom-property-names'])
def test_colour_names_outside_colour_positions_pass(css):
    validate_source_html(source(head=f'<style>{css}</style>'))


def test_svg_text_decoration_without_a_colour_passes():
    validate_source_html(source('<svg><text text-decoration="underline">x</text></svg>'))


@pytest.mark.parametrize('animation', [
    '<set attributeName="fill" to="red"/>',
    '<animate attributeName="fill" values="#000;#fff" dur="1s"/>',
    '<set attributeName="stroke" to="rgb(0 0 0)"/>',
    '<animate attributeName="stroke" from="navy" to="teal" dur="1s"/>',
    '<set attributeName="color" to="red"/>',
    '<animate attributeName="color" by="blue" dur="1s"/>',
    '<set attributeName="fill" to="var(--chart-1)"/>',
    '<animate attributeName="stroke" values="var(--chart-1);var(--chart-2)" dur="1s"/>',
    '<set attributeName="color" to="var(--doc-fg)"/>',
    '<set attributeName=" Stop-Color " to="var(--doc-accent)"/>',
    '<animate attributeName="filter" values="none;drop-shadow(0 0 2px red)" dur="1s"/>',
    '<set attributeName="text-decoration-color" to="var(--doc-accent)"/>',
], ids=['set-fill', 'animate-fill', 'set-stroke', 'animate-stroke', 'set-color', 'animate-color-by',
        'set-fill-token', 'animate-stroke-tokens', 'set-color-token', 'set-stop-color-case', 'animate-filter-literal',
        'set-text-decoration-color'])
def test_an_svg_animation_of_a_colour_refuses(animation):
    # A colour-valued target is refused like a paint attribute, tokens included (H10).
    assert refusal(source(f'<svg aria-hidden="true"><rect>{animation}</rect></svg>')) == 'source_color_literal'


@pytest.mark.parametrize('animation', [
    '<animate attributeName="filter" values="none;drop-shadow(0 0 2px var(--chart-1))" dur="1s"/>',
    '<animate attributeName="opacity" values="0;1" dur="1s" fill="freeze"/>',
    '<set attributeName="text-decoration-line" to="underline"/>',
    '<animate attributeName="text-decoration-style" values="solid;dotted" dur="1s"/>',
], ids=['filter-token', 'opacity', 'text-decoration-line', 'text-decoration-style'])
def test_an_svg_animation_of_other_values_passes(animation):
    validate_source_html(source(f'<svg aria-hidden="true"><rect>{animation}</rect></svg>'))


def scanner_lines(css: str) -> int:
    """Python lines the CSS scanner executes: a work count that does not depend on machine speed."""
    count = 0

    def local(frame, event, arg):
        nonlocal count
        count += event == 'line'
        return local

    def start(frame, event, arg):
        return local if frame.f_code.co_filename == source_html_css.__file__ else None

    previous_trace = sys.gettrace()
    sys.settrace(start)
    try:
        source_html_css.SourceCss().stylesheet(css, 'style')
    finally:
        sys.settrace(previous_trace)
    return count


@pytest.mark.parametrize('opener', ['f(', 'linear-gradient('])
def test_nested_functions_take_linear_work(opener):
    # Rescanning the open functions for every token made this quadratic (ratio near 4).
    def work(depth: int) -> int:
        trace = sys.gettrace()
        lines = scanner_lines('p{margin:' + opener * depth + '0' + ')' * depth + '}')
        assert sys.gettrace() is trace
        return lines

    assert 1.8 < work(4000) / work(2000) < 2.2
