from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.content.candidate_workspace_identity import workspace_content_hash
from app.content.source_html_rules import MAX_BYTES, SourceHTMLValidationError
from app.core.source_html import check_source_stamp, extract_source_text, static_source_stamp, validate_source_html

FIXTURES = Path(__file__).resolve().parents[3] / 'apps/api/fixtures/source_html_v1'
# Shared with the source frame renderer, which must accept exactly these prefixes.
HEAD_PREFIX_CASES = json.loads((FIXTURES / 'head_prefix_cases.json').read_text(encoding='utf-8'))
DATA = '<script type="application/json" data-source-data="figures">{"west": 1.42}</script>'
PREFIX = '<!DOCTYPE html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
EXTERNAL = 'https://example.com/x.png'


def source(body: str = '<p>Text</p>', head: str = '') -> str:
    return f'{PREFIX}<title>Source</title>{head}\n</head>\n<body>\n{body}\n</body>\n</html>\n'


def refusal(content: str) -> str:
    with pytest.raises(SourceHTMLValidationError) as caught:
        validate_source_html(content)
    return caught.value.rule


@pytest.mark.parametrize('name', ['q3-regional-dashboard.html', 'fwd-q3-west-from-dana.html'])
def test_mockup_sources_pass(name):
    validate_source_html((FIXTURES / name).read_text(encoding='utf-8'))


@pytest.mark.parametrize('case', HEAD_PREFIX_CASES, ids=[case['name'] for case in HEAD_PREFIX_CASES])
def test_head_prefix_corpus(case):
    if case['accepted']:
        validate_source_html(case['input'])
    else:
        assert refusal(case['input']) == 'source_head_order'


@pytest.mark.parametrize('body, head', [
    ('<img src="data:image/png;base64,iVBORw0KGgo=" alt="Logo">', ''),
    ('<p style="background:url(&quot;data:image/webp;base64,UklGRg==&quot;)">x</p>', ''),
    ('<p class="brand">x</p>', '<style>@font-face{font-family:Brand;src:url(data:font/woff2;base64,d09GMgAB)}</style>'),
    ('<svg viewBox="0 0 10 10"><a href="#top"><rect style="fill:var(--chart-1)">'
     '<animate attributeName="x" to="5" dur="1s" fill="freeze"></animate></rect></a></svg>', ''),
    ('<svg><rect class="bar" clip-path="url(#clip)"></rect></svg>', '<style>rect.bar{fill:var(--chart-1)}'
     '.a{fill:url(#gradient)} .b{clip-path:url(#clip)} .c{mask:url("#fade")} .d{marker-end:url(#arrow)}</style>'),
    ('<svg><title>Revenue &lt; Plan</title><desc>West &lt; plan</desc></svg>', ''),
    ('<svg><style/><rect style="fill:var(--chart-1)"/></svg>', ''),
    ('<svg><foreignObject><style>@media (width < 600px){p{margin:0}}</style>'
     '<p>Revenue &lt; plan <b>by region</b></p></foreignObject></svg>', ''),
    ('<math><annotation-xml encoding="text/html"><p>Revenue</p></annotation-xml></math>', ''),
    # A browser keeps this whole comment-like text inside the script, so no iframe exists.
    (f'{DATA}<script><!-- var s = "<script></script><iframe>"; --></script>', ''),
    (f'{DATA}<script>//<![CDATA[\ndraw();\n//]]></script>', ''),
    ('<a href="https://example.com/report">Full report</a>', ''),
    (f'<button onclick="draw()">Redraw</button>{DATA}<script>function draw() {{}}</script>', ''),
    ('<script type="application/json" data-source-data="">{}</script>'
     '<script type="application/json" data-source-data="Q3 *draft*">{}</script>'
     '<script type="application/json" data-source-data="Q3 *draft*">[]</script><script>draw()</script>', ''),
], ids=['img-data', 'style-attr-data-url', 'font-face', 'svg-fragment', 'css-paint-and-fragments',
        'svg-escaped-label', 'self-closing-svg-style', 'foreign-object-html', 'annotation-xml',
        'script-double-escaped', 'legacy-cdata-script-wrapper', 'link', 'script-with-data',
        'free-form-data-names'])
def test_allowed_constructs_pass(body, head):
    validate_source_html(source(body, head))


def test_content_after_html_joins_the_body():
    validate_source_html(source() + '<p>After the document</p>')


@pytest.mark.parametrize('body, head', [
    ('', '<link rel="stylesheet" href="https://cdn.example/site.css">'),
    ('', '<meta http-equiv="refresh" content="0;url=https://example.com">'),
    ('<iframe srcdoc="<p>x</p>"></iframe>', ''),
    ('<form><input name="q"></form>', ''),
    ('<template><embed src="data:image/png;base64,AAAA"></template>', ''),
    ('<noscript><p>Enable scripts</p></noscript>', ''),
    ('<noscript><style></noscript><iframe src="https://example.com/x"></style>', ''),
    ('<svg><mi><style><noscript></noscript></style></mi></svg>', ''),
    ('<div>' * 5000 + '<link href="https://example.com/x.css">' + '</div>' * 5000, ''),
    # A browser renders a declarative shadow root, which the text projection leaves out.
    ('<div><template shadowrootmode="open"><p>Shown</p></template></div>', ''),
    ('<div><template shadowroot="open"><p>Shown</p></template></div>', ''),
], ids=['link', 'meta-refresh', 'iframe', 'form', 'in-template', 'noscript', 'noscript-then-iframe',
        'noscript-in-foreign-style', 'deep-nesting', 'shadow-root', 'legacy-shadow-root'])
def test_forbidden_elements_refuse(body, head):
    assert refusal(source(body, head)) == 'source_forbidden_element'


@pytest.mark.parametrize('body, head', [
    (f'<img src="{EXTERNAL}" alt="">', ''),
    ('<img src="data:image/svg+xml;base64,PHN2Zz4=" alt="">', ''),
    ('<img alt="Logo">', ''),
    (f'<img src="data:image/png;base64,AAAA" srcset="{EXTERNAL} 2x" alt="">', ''),
    (f'{DATA}<script src="https://cdn.example/chart.js"></script>', ''),
    (f'<table background="{EXTERNAL}"><tr><td>x</td></tr></table>', ''),
    # A browser merges a repeated body tag's attributes onto the body.
    (f'<p>x</p><body background="{EXTERNAL}">', ''),
    ('<a href="https://example.com" ping="https://example.com/track">x</a>', ''),
    (f'<svg><image href="{EXTERNAL}"></image></svg>', ''),
    ('<svg><use href="sprites.svg#icon"></use></svg>', ''),
    # In SVG, style and title content is markup: the img leaves the SVG, or sits in an HTML integration point.
    (f'<svg><style><img src="{EXTERNAL}"></style></svg>', ''),
    (f'<svg><title><img src="{EXTERNAL}"></title></svg>', ''),
    (f'<svg><mi><style><img src="{EXTERNAL}"></style></mi></svg>', ''),
    ('<svg><rect clip-path="url(https://example.com/p.svg#c)"></rect></svg>', ''),
    ('<svg><rect clip-path="u\\72&#13;&#10;l(https://example.com/p.svg#c)"></rect></svg>', ''),
    ('', f'<style>body{{background:url({EXTERNAL})}}</style>'),
    ("<p style=\"background-image:url('//example.com/x.png')\">x</p>", ''),
    (f'<p style="background:u\\72&#13;&#10;l({EXTERNAL})">x</p>', ''),
    (f'<svg><style>.x{{background:u&#x72;l({EXTERNAL})}}</style></svg>', ''),
    ('<svg><style>@&#x69;mport "https://example.com/x.css";</style></svg>', ''),
    ('', '<style>@import "https://example.com/x.css";</style>'),
    ('', f'<style>.x{{background:image-set("{EXTERNAL}" 1x)}}</style>'),
    ('', f'<style>.x{{background:\\75 rl({EXTERNAL})}}</style>'),
    ('', '<style>.x{background:url(data:font/woff2;base64,AAAA)}</style>'),
    ('', '<style>.x{fill:url(sprites.svg#gradient)}</style>'),
], ids=['img-http', 'img-svg-data', 'img-no-src', 'srcset', 'script-src', 'background-attr',
        'repeated-body-background', 'ping', 'svg-image', 'svg-use', 'svg-style-markup', 'svg-title-markup',
        'foreign-style-markup', 'svg-css-url', 'svg-css-url-crlf-escape', 'css-url', 'style-attr-url',
        'style-attr-url-crlf-escape', 'svg-style-entity-url', 'svg-style-entity-import', 'import', 'image-set',
        'escaped-url', 'font-outside-font-face', 'other-document-fragment'])
def test_external_resources_refuse(body, head):
    assert refusal(source(body, head)) == 'source_external_resource'


@pytest.mark.parametrize('content', [
    source().replace('<title>Source</title>', ''),
    source().replace('<title>Source</title>', '<title> </title>'),
    source().replace('<title>Source</title>', '<title>One</title><title>Two</title>'),
    source('<p>\ud800</p>'),
], ids=['no-title', 'blank-title', 'two-titles', 'lone-surrogate'])
def test_incomplete_documents_refuse(content):
    assert refusal(content) == 'source_document'


def test_frameset_document_is_refused_not_raised():
    content = f'{PREFIX}<title>Source</title>\n</head>\n<frameset><frame src="https://example.com/"></frameset>\n</html>\n'
    assert refusal(content) == 'source_forbidden_element'
    with pytest.raises(SourceHTMLValidationError):
        extract_source_text(content)


def test_file_size_limit_is_inclusive():
    padding = MAX_BYTES - len(source('<p></p>').encode('utf-8'))
    validate_source_html(source('<p>' + 'x' * padding + '</p>'))
    assert refusal(source('<p>' + 'x' * (padding + 1) + '</p>')) == 'source_file_size'


@pytest.mark.parametrize('body', [
    '<script>draw()</script>',
    '<script type="application/json">{"west": 1.42}</script>',
    '<button onclick="draw()">Redraw</button>',
    '<a href=" java\tscript:draw()">Redraw</a>',
], ids=['script', 'unnamed-json', 'event-handler', 'javascript-url'])
def test_script_without_data_block_refuses(body):
    assert refusal(source(body)) == 'source_data_block_missing'


@pytest.mark.parametrize('payload', ['', '{"west": }', '{"west": NaN}', '{"west": 1e400}', '{"west": 1, "west": 2}',
                                     '{"note": "\\ud800"}'],
                         ids=['empty', 'syntax', 'nan', 'overflow', 'repeated-key', 'lone-surrogate'])
def test_data_block_json_refuses(payload):
    body = f'<script type="application/json" data-source-data="figures">{payload}</script><script>draw()</script>'
    assert refusal(source(body)) == 'source_data_block_json'


@pytest.mark.parametrize('body', [
    f'{DATA}<script>const pc = new RTCPeerConnection();</script>',
    f'{DATA}<script>const make = window["webkitRTCPeerConnection"];</script>',
    f'{DATA}<script>window.mozRTCPeerConnection && 1;</script>',
    f'{DATA}<button onclick="pc.createDataChannel(\'x\') instanceof RTCDataChannel">Go</button>',
    f'{DATA}<a href="javascript:new RTCPeerConnection()">Go</a>',
    f'{DATA}<svg><script>new RTCPeerConnection()</script></svg>',
    # In SVG, style content is markup, so this script is a real SVG script element.
    f'{DATA}<svg><mi><style><script>new RTCPeerConnection()</script></style></mi></svg>',
], ids=['constructor', 'webkit-string', 'moz', 'event-handler', 'javascript-url', 'svg-script', 'foreign-style-script'])
def test_webrtc_names_refuse(body):
    assert refusal(source(body)) == 'source_webrtc'


@pytest.mark.parametrize('body', [
    f'{DATA}<script>const note = "rtcpeerconnection is not used";</script>',
    '<p>Our RTCPeerConnection rollout slipped to Q4.</p>'
    '<script type="application/json" data-source-data="notes">{"topic": "RTCDataChannel"}</script>',
], ids=['other-case', 'text-and-data-block'])
def test_webrtc_names_outside_scripts_pass(body):
    validate_source_html(source(body))


@pytest.mark.parametrize('animation', [
    '<set attributeName="filter" to="url(https://x.example/f)"/>',
    '<animate attributeName="filter" values="url(#a);url(\'https://x.example/f\')"/>',
    '<animate attributeName="mask" from="url(https://x.example/m)" to="url(#m)"/>',
    '<set attributeName="style" to="background:url(https://x.example/b)"/>',
], ids=['set-to', 'animate-values', 'animate-from', 'style-value'])
def test_an_svg_animation_value_cannot_load_a_resource(animation):
    assert refusal(source(f'<svg aria-hidden="true"><rect>{animation}</rect></svg>')) == 'source_external_resource'


@pytest.mark.parametrize('animation', [
    '<set attributeName="filter" to="url(#local)"/>', '<animate attributeName="x" values="0;10"/>', '<discard/>'])
def test_an_svg_animation_needs_the_headless_check_and_its_stamp(animation):
    content = source(f'<svg aria-hidden="true"><rect>{animation}</rect></svg>')
    assert static_source_stamp(content) is None
    with pytest.raises(SourceHTMLValidationError) as caught:
        check_source_stamp(content, {})
    assert caught.value.rule == 'source_unchecked'
    check_source_stamp(content, {'source_checked_sha256': workspace_content_hash(content)})


def test_stamp_must_match_the_content_hash():
    # A data block is a script element, so this source needs the stamp; a source without a script does not.
    check_source_stamp(source(), {})
    content = source('<p>Text</p><script type="application/json" data-source-data="d">{}</script>')
    check_source_stamp(content, {'source_checked_sha256': workspace_content_hash(content)})
    for metadata in (None, {}, {'source_checked_sha256': workspace_content_hash(source('<p>Edited</p>'))}):
        with pytest.raises(SourceHTMLValidationError) as caught:
            check_source_stamp(content, metadata)
        assert caught.value.rule == 'source_unchecked'
