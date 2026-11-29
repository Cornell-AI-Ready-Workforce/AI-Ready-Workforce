from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from app.core.source_html import (
    extract_source_text,
    normalize_quote,
    quote_sha256,
    quote_verified,
    render_source_markdown,
    render_source_text,
)

FIXTURES = Path(__file__).resolve().parents[3] / 'apps/api/fixtures/source_html_v1'
PREFIX = '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'


def source(body: str, head: str = '', title: str = 'Source') -> str:
    return f'{PREFIX}<title>{title}</title>{head}\n</head>\n<body>\n{body}\n</body>\n</html>\n'


def fixture_projection(name: str) -> dict:
    return extract_source_text((FIXTURES / f'{name}.html').read_text(encoding='utf-8'))


def test_scripts_styles_templates_and_noscript_are_excluded():
    projection = extract_source_text(source(
        '<p>Before<script>document.write("drawn")</script> after</p>'
        '<style>p{margin:0}</style><template><p>Template copy</p></template>'
        '<noscript><p>Enable scripts</p></noscript><!-- reviewer note -->'
        '<script type="application/json" data-source-data="figures">{"west": "1.42"}</script><p>End</p>'))
    assert projection['text'] == 'Before after\n\nEnd'


def test_blocks_are_separated_and_whitespace_collapses():
    projection = extract_source_text(source(
        '<h1>Q3   review</h1><p>West\n   fell <b>11%</b>.<br>Plan held.</p>'
        '<ul><li>One</li><li>Two</li></ul><table><tr><td>North</td><td>2.31</td></tr></table>'
        '<span>in</span><span>line</span>'
        '<svg viewBox="0 0 10 10"><text>South</text><text>East</text></svg>', title='  Q3\n review '))
    assert projection['title'] == 'Q3 review'
    assert projection['text'] == (
        'Q3 review\n\nWest fell 11%. Plan held.\n\nOne\n\nTwo\n\nNorth\n\n2.31\n\ninline\n\nSouth\n\nEast')


def test_unicode_and_entities_survive_without_normalization():
    decomposed = 'Café'
    projection = extract_source_text(source(
        f'<p>{decomposed} — Q3’s “final” 📈 &amp; more&nbsp;&nbsp;here</p>'))
    assert projection['text'] == f'{decomposed} — Q3’s “final” 📈 & more here'


def test_data_blocks_follow_document_order():
    projection = extract_source_text(source(
        '<p>Body</p><script type="application/json" data-source-data="second">[1, "two"]</script>',
        head='<script type="application/json" data-source-data="first">{"unit": "USD millions"}</script>'))
    assert projection['data'] == [
        {'name': 'first', 'value': {'unit': 'USD millions'}},
        {'name': 'second', 'value': [1, 'two']},
    ]


def test_markdown_renders_title_text_then_fenced_data():
    projection = {
        'title': 'Q3 notes',
        'text': 'West fell.\n\nPlan held.',
        'data': [{'name': 'figures', 'value': {'note': 'use ```code```', 'west': 1.42}}],
    }
    assert render_source_markdown(projection) == (
        '# Q3 notes\n\nWest fell.\n\nPlan held.\n\n## figures\n\n'
        '````json\n{\n"note": "use ```code```",\n"west": 1.42\n}\n````')


def test_text_projection_keeps_literal_punctuation_searchable():
    content = source('<p>R&amp;D [draft] x_y &lt;tag&gt; **bold**</p>'
                     '<script type="application/json" data-source-data="R&amp;D [draft]">{"note": "x_y"}</script>')
    text = render_source_text(extract_source_text(content))
    for needle in ('R&D [draft] x_y <tag> **bold**', '## R&D [draft]', '"note": "x_y"'):
        assert needle in text
    assert 'R&D' not in render_source_markdown(extract_source_text(content))


def test_dashboard_figures_sit_on_short_searchable_lines():
    lines = render_source_text(fixture_projection('q3-regional-dashboard')).split('\n')
    index = next(index for index, line in enumerate(lines) if '2026-09' in line)
    assert len(lines[index]) < 200
    assert lines[index + 2:index + 5] == ['"revenue": 2.57,', '"plan": 2.56,', '"orders": 4263,']


def test_markdown_keeps_source_text_literal():
    projection = {'title': '<b>Q3</b> *notes*', 'data': [], 'text': '\n\n'.join([
        '<iframe src="https://example.com/x"></iframe>', '**x** and [x](y)', '```js', '- item', '2026. A year',
        'R&D | 50%'])}
    assert render_source_markdown(projection) == '\n\n'.join([
        r'# \<b\>Q3\</b\> \*notes\*', r'\<iframe src="https://example.com/x"\>\</iframe\>',
        r'\*\*x\*\* and \[x\](y)', r'\`\`\`js', r'\- item', r'2026\. A year', r'R\&D \| 50%'])


def test_markdown_size_grows_linearly_with_nested_data():
    payload = '[' * 300 + ','.join(['0'] * 9000) + ']' * 300
    content = source(f'<p>Deep</p><script type="application/json" data-source-data="deep">{payload}</script>')
    rendered = render_source_markdown(extract_source_text(content))
    assert len(rendered.encode('utf-8')) <= 2 * len(content.encode('utf-8'))


def test_quote_search_walks_deeply_nested_data():
    payload = '[' * 1100 + '"Deep West note"' + ']' * 1100
    projection = extract_source_text(source(
        f'<p>Deep</p><script type="application/json" data-source-data="deep">{payload}</script>'))
    assert quote_verified('West note', projection)


def test_markdown_headings_escape_data_block_names():
    projection = {'title': 'Q3', 'text': '', 'data': [
        {'name': 'Q3 <b>*draft*</b>\n## [x](y) | `z`', 'value': 1},
        {'name': '', 'value': 2},
        {'name': 'regional-revenue', 'value': 3},
    ]}
    assert render_source_markdown(projection).split('\n\n')[1::2] == [
        r'## Q3 \<b\>\*draft\*\</b\> \#\# \[x\](y) \| \`z\`', '##', '## regional-revenue']


def test_markdown_encodes_as_utf8_with_escaped_astral_characters():
    projection = extract_source_text(source(
        '<p>Trend</p><script type="application/json" data-source-data="trend">{"chart": "\\ud83d\\udcc8 up"}</script>'))
    assert render_source_markdown(projection).encode('utf-8').endswith('"chart": "📈 up"\n}\n```'.encode('utf-8'))


def test_content_after_html_and_deep_nesting_are_projected():
    projection = extract_source_text(source('<div>' * 5000 + 'Deep' + '</div>' * 5000) + '<p>After</p>')
    assert projection['text'] == 'Deep\n\nAfter'


def test_svg_cdata_is_ordinary_text():
    projection = extract_source_text(source('<svg><text><![CDATA[Sales < Plan]]></text></svg>'))
    assert projection['text'] == 'Sales < Plan'


def test_escaped_svg_labels_stay_in_the_text():
    projection = extract_source_text(source('<svg><title>Revenue &lt; Plan</title><text>West</text></svg>'))
    assert projection['text'] == 'Revenue < Plan\n\nWest'


@pytest.mark.parametrize('render, suffix', [(render_source_text, 'txt'), (render_source_markdown, 'md')],
                         ids=['text', 'markdown'])
@pytest.mark.parametrize('name', ['q3-regional-dashboard', 'fwd-q3-west-from-dana'])
def test_mockup_sources_render_their_goldens(name, render, suffix):
    golden = (FIXTURES / f'{name}.{suffix}').read_text(encoding='utf-8')
    assert render(fixture_projection(name)) + '\n' == golden


def test_quote_normalization_and_hash():
    raw = '  Café\t\n— West gap  '
    assert normalize_quote(raw) == 'Café — West gap'
    assert quote_sha256(raw) == quote_sha256('Café — West gap')
    assert quote_sha256(raw) == hashlib.sha256('Café — West gap'.encode('utf-8')).hexdigest()


@pytest.mark.parametrize('quote, verified', [
    ('$7.65M', True),                    # static KPI text
    ('Revenue\n$7.65M', True),           # selection across the label and value
    ('USD millions', True),              # data-block string value only
    ('West', True),                      # data-block string, repeated per period
    ('$2.53M', False),                   # Jul revenue the script draws from 2.53
    ('$1.42M', False),                   # West tooltip value
    ('vs_plan_pct', False),              # keys are not values
])
def test_dashboard_quotes(quote, verified):
    assert quote_verified(quote, fixture_projection('q3-regional-dashboard')) is verified


def test_email_quotes_match_across_blocks_and_normalization():
    projection = fixture_projection('fwd-q3-west-from-dana')
    assert quote_verified('What caused it?\n\nWhat will we do in Q4?', projection)
    assert quote_verified('  Thursday’s   leadership\treview ', projection)
    assert not quote_verified('Thursday\'s leadership review', projection)


def test_quote_verification_matches_nfc_forms():
    projection = extract_source_text(source('<p>Café sales</p>'))
    assert quote_verified('Café sales', projection)


def test_blank_quote_is_rejected():
    with pytest.raises(ValueError):
        quote_verified(' \n\t', fixture_projection('fwd-q3-west-from-dana'))
